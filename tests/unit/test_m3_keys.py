"""M3-S1 — AEAD, key backends, per-profile DEK wrapping and rotation."""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest

from pagehand.adapters.crypto.aead import derive_key, derive_master, open_, seal
from pagehand.adapters.crypto.keys import (
    EncryptedFileBackend,
    EnvBackend,
    build_backend,
)
from pagehand.adapters.memory.profiles import InMemoryProfileStore
from pagehand.application.keys import KeyService
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.keys import dek_aad, state_aad
from tests.fakes.keys import FakeKeyBackend

_KEY = bytes(range(32))
_SECRET = base64.urlsafe_b64encode(_KEY).decode()


def _env(**overrides: str) -> dict[str, str]:
    env = {"PAGEHAND_MASTER_KEY": _SECRET}
    env.update(overrides)
    return env


def _store() -> tuple[InMemoryProfileStore, str]:
    store = InMemoryProfileStore()
    profile = store.ensure(profile_id="p_1", name="work", now_ms=1)
    return store, profile.profile_id


def test_t300_aes_gcm_round_trip() -> None:
    from pagehand.application.keys import ALG

    assert ALG == "AES-256-GCM"
    nonce, ciphertext = seal(_KEY, b"ciphertext-only", aad=dek_aad("p_1"))
    assert open_(_KEY, nonce, ciphertext, aad=dek_aad("p_1")) == b"ciphertext-only"
    with pytest.raises(PageHandError) as short_secret:
        derive_master(b"short", b"salt")
    assert short_secret.value.code is ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError) as short_key:
        derive_key(b"short", b"info")
    assert short_key.value.code is ErrorCode.KEY_MISMATCH
    with pytest.raises(PageHandError) as seal_nonce:
        seal(_KEY, b"x", aad=b"a", nonce=b"short")
    assert seal_nonce.value.code is ErrorCode.KEY_MISMATCH
    with pytest.raises(PageHandError) as open_nonce:
        open_(_KEY, b"short", b"ciphertext", aad=b"a")
    assert open_nonce.value.code is ErrorCode.KEY_MISMATCH


def test_t301_tampered_ciphertext_is_key_mismatch() -> None:
    nonce, ciphertext = seal(_KEY, b"state", aad=dek_aad("p_1"))
    tampered = bytearray(ciphertext)
    tampered[-1] ^= 0x01
    with pytest.raises(PageHandError) as exc:
        open_(_KEY, nonce, bytes(tampered), aad=dek_aad("p_1"))
    assert exc.value.code is ErrorCode.KEY_MISMATCH


def test_t302_nonce_is_unique_per_seal() -> None:
    first_nonce, first = seal(_KEY, b"same", aad=b"a")
    second_nonce, second = seal(_KEY, b"same", aad=b"a")
    assert first_nonce != second_nonce
    assert first != second


def test_t303_scrypt_master_is_salted_and_deterministic() -> None:
    one = derive_master(_KEY, b"salt-a")
    assert one == derive_master(_KEY, b"salt-a")
    assert one != derive_master(_KEY, b"salt-b")
    assert len(one) == 32


def test_t304_hkdf_domain_separation() -> None:
    dek = derive_key(_KEY, b"pagehand:dek:v1")
    state = derive_key(_KEY, b"pagehand:state:v1")
    assert dek != state
    assert len(dek) == 32


def test_t305_no_backend_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(PageHandError) as exc:
        build_backend(
            env={}, key_root=tmp_path, prefer="auto", get_password=lambda service, user: None
        )
    assert exc.value.code is ErrorCode.KEY_BACKEND_UNAVAILABLE
    assert "reasons" in exc.value.details
    assert not list(tmp_path.glob("*")), "no plaintext key file may be created"


def test_t306_env_backend_requires_dev_flag_and_panics_in_prod(tmp_path: Path) -> None:
    with pytest.raises(PageHandError) as exc:
        EnvBackend(_env(PAGEHAND_APP_ENV="production", PAGEHAND_DEV_KEYS="1"))
    assert exc.value.code is ErrorCode.CONFIG_INVALID

    disabled = EnvBackend(_env())
    assert disabled.available() is False
    with pytest.raises(PageHandError) as denied:
        disabled.wrap(b"x" * 32, aad=b"a")
    assert denied.value.code is ErrorCode.KEY_BACKEND_UNAVAILABLE
    assert "PAGEHAND_DEV_KEYS" in denied.value.message

    enabled = EnvBackend(_env(PAGEHAND_DEV_KEYS="1"))
    assert enabled.available() is True
    key_id, wrapped = enabled.wrap(b"y" * 32, aad=b"a")
    assert enabled.unwrap(wrapped, aad=b"a", key_id=key_id) == b"y" * 32
    assert len(enabled.new_dek()) == 32


def test_t307_keyring_request_without_backend_is_named(tmp_path: Path) -> None:
    with pytest.raises(PageHandError) as exc:
        build_backend(
            env={},
            key_root=tmp_path,
            prefer="keyring",
            get_password=lambda service, user: None,
        )
    assert exc.value.code is ErrorCode.KEYRING_UNAVAILABLE


def test_t308_dek_aad_binds_profile() -> None:
    backend = FakeKeyBackend()
    _store_obj, profile_id = _store()
    key_id, wrapped = backend.wrap(b"z" * 32, aad=dek_aad(profile_id))
    assert backend.unwrap(wrapped, aad=dek_aad(profile_id), key_id=key_id) == b"z" * 32
    with pytest.raises(PageHandError) as exc:
        backend.unwrap(wrapped, aad=dek_aad("p_2"), key_id=key_id)
    assert exc.value.code is ErrorCode.KEY_MISMATCH


def test_t309_rotate_rewraps_only_the_dek() -> None:
    store, profile_id = _store()
    service = KeyService(FakeKeyBackend(), store)
    first = service.ensure_dek(profile_id, now_ms=1)
    dek_before = service.unwrap_dek(profile_id, now_ms=2)
    rotated = service.rotate(profile_id, now_ms=3)
    dek_after = service.unwrap_dek(profile_id, now_ms=4)
    assert rotated.key_id != first.key_id
    assert rotated.wrapped != first.wrapped
    assert dek_before == dek_after


def test_t339_ensure_dek_is_one_row_per_profile() -> None:
    store, profile_id = _store()
    backend = FakeKeyBackend()
    service = KeyService(backend, store)
    first = service.ensure_dek(profile_id, now_ms=1)
    second = service.ensure_dek(profile_id, now_ms=2)
    assert first.key_id == second.key_id
    assert store.stats()["keys"] == 1
    assert service.backend_name == "fake"
    assert service.backend_reason() == "fake backend"

    class _Short(FakeKeyBackend):
        def new_dek(self) -> bytes:
            return b"short"

    short_store, short_profile = _store()
    with pytest.raises(PageHandError) as exc:
        KeyService(_Short(), short_store).ensure_dek(short_profile, now_ms=3)
    assert exc.value.code is ErrorCode.KEY_MISMATCH


def test_t606_rotation_changes_key_id_not_dek() -> None:
    store, profile_id = _store()
    service = KeyService(FakeKeyBackend(), store)
    first = service.ensure_dek(profile_id, now_ms=1)
    before = service.unwrap_dek(profile_id, now_ms=2)
    rotated = service.rotate(profile_id, now_ms=3)
    assert rotated.key_id != first.key_id
    assert service.unwrap_dek(profile_id, now_ms=4) == before


def test_t608_wrapped_dek_tamper_is_key_mismatch() -> None:
    store, profile_id = _store()
    service = KeyService(FakeKeyBackend(), store)
    record = service.ensure_dek(profile_id, now_ms=1)
    tampered = bytearray(record.wrapped)
    tampered[-1] ^= 0x01
    store.save_key(
        profile_id=profile_id,
        key_id=record.key_id,
        wrapped=bytes(tampered),
        alg=record.alg,
        now_ms=2,
    )
    with pytest.raises(PageHandError) as exc:
        service.unwrap_dek(profile_id, now_ms=3)
    assert exc.value.code is ErrorCode.KEY_MISMATCH


def test_t609_aad_excludes_key_id() -> None:
    assert dek_aad("p_1", key_id="k1") == dek_aad("p_1", key_id="k2")
    assert b"p_1" in dek_aad("p_1")
    assert b"k1" not in dek_aad("p_1", key_id="k1")
    with pytest.raises(PageHandError) as exc:
        dek_aad("")
    assert exc.value.code is ErrorCode.SECRET_HANDLE_INVALID
    assert state_aad("p_1").endswith(b"p_1")
    with pytest.raises(PageHandError) as state_error:
        state_aad("")
    assert state_error.value.code is ErrorCode.SECRET_HANDLE_INVALID


def test_encrypted_file_backend_creates_private_key_and_survives_restart(tmp_path: Path) -> None:
    backend = EncryptedFileBackend(tmp_path, _env())
    assert backend.available() is True
    key_path = tmp_path / "master.key.enc"
    assert key_path.exists()
    if os.name != "nt":
        assert key_path.stat().st_mode & 0o777 == 0o600
    key_id, wrapped = backend.wrap(b"d" * 32, aad=b"aad")
    again = EncryptedFileBackend(tmp_path, _env())
    assert again.unwrap(wrapped, aad=b"aad", key_id=key_id) == b"d" * 32
    key_path.write_bytes(b"corrupt")
    broken = EncryptedFileBackend(tmp_path, _env())
    assert broken.available() is False
    assert "unreadable" in broken.reason()


def test_encrypted_file_without_env_is_unavailable(tmp_path: Path) -> None:
    backend = EncryptedFileBackend(tmp_path, {})
    assert backend.available() is False
    assert "PAGEHAND_MASTER_KEY" in backend.reason()
    with pytest.raises(PageHandError) as exc:
        backend.new_dek()
    assert exc.value.code is ErrorCode.KEY_BACKEND_UNAVAILABLE


def test_keyring_backend_available_and_wraps(tmp_path: Path) -> None:
    def get_password(service: str, user: str) -> str:
        assert service == "pagehand"
        assert user == "master"
        return _SECRET

    backend = build_backend(env={}, key_root=tmp_path, prefer="keyring", get_password=get_password)
    assert backend.name == "keyring"
    key_id, wrapped = backend.wrap(b"r" * 32, aad=b"aad")
    assert backend.unwrap(wrapped, aad=b"aad", key_id=key_id) == b"r" * 32


def test_auto_chain_uses_file_before_dev_env(tmp_path: Path) -> None:
    backend = build_backend(
        env=_env(PAGEHAND_DEV_KEYS="1"),
        key_root=tmp_path,
        prefer="auto",
        get_password=lambda service, user: None,
    )
    assert backend.name == "encrypted_file"
    env_backend = build_backend(
        env=_env(PAGEHAND_DEV_KEYS="1"),
        key_root=tmp_path,
        prefer="env",
        get_password=lambda service, user: None,
    )
    assert env_backend.name == "env"
