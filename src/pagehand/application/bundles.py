"""Portable profile/state bundles — encrypted export and validated import.

Why: portability must not weaken at-rest security. The bundle key is derived from
an operator passphrase (never the master key), the manifest is value-free, and
the ciphertext is bound to that manifest by AAD. Import validates everything
before a single state write.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from pagehand.application.audit import AuditLog
from pagehand.application.bundle_support import (
    assert_importable,
    audit_bundle,
    checkpoint_auth_epoch,
    checkpoint_metadata,
    checkpoint_payload,
    payload_object,
    profile_payload,
    read_bundle_manifest,
    require_carriers,
    state_from_payload,
)
from pagehand.application.profiles import ProfilesService
from pagehand.application.state import LoadedCheckpoint, StateService
from pagehand.domain.bundle import (
    BUNDLE_INCLUDES,
    MAX_BUNDLE_BYTES,
    BundleManifest,
    compose_bundle,
    manifest_aad,
    manifest_bytes,
    merge_bundle,
    payload_counts,
    split_bundle,
    state_subset,
)
from pagehand.domain.checkpoint import Checkpoint, allocate_seq
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Profile
from pagehand.domain.state import StorageState
from pagehand.domain.state_payload import (
    StateBudget,
    enforce_budget,
    state_payload,
)
from pagehand.ports.bundles import BundleStore
from pagehand.ports.clock import Clock
from pagehand.ports.crypto import Cipher
from pagehand.ports.ids import IdGenerator
from pagehand.ports.kdf import PassphraseKdf
from pagehand.ports.passphrase import PassphraseSource

_MODES = {"merge", "replace"}


class BundleService:
    def __init__(
        self,
        cipher: Cipher,
        kdf: PassphraseKdf,
        passphrase: PassphraseSource,
        store: BundleStore,
        profiles: ProfilesService,
        state: StateService | None,
        clock: Clock,
        ids: IdGenerator,
        *,
        budget: StateBudget | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._cipher = cipher
        self._kdf = kdf
        self._passphrase = passphrase
        self._store = store
        self._profiles = profiles
        self._state = state
        self._clock = clock
        self._ids = ids
        self._budget = budget or StateBudget()
        self._audit = audit

    def export_profile(
        self,
        profile_id: str,
        *,
        include: list[str] | None = None,
        name: str | None = None,
        passphrase_ref: str | None = None,
    ) -> dict[str, object]:
        profile = self._profiles.get(profile_id)
        loaded = self._load(profile_id)
        return self._export(
            kind="profile",
            profile=profile,
            loaded=loaded,
            include=include,
            name=name,
            passphrase_ref=passphrase_ref,
        )

    def export_state(
        self,
        profile_id: str,
        *,
        include: list[str] | None = None,
        name: str | None = None,
        passphrase_ref: str | None = None,
    ) -> dict[str, object]:
        profile = self._profiles.get(profile_id)
        loaded = self._load(profile_id)
        return self._export(
            kind="state",
            profile=profile,
            loaded=loaded,
            include=include,
            name=name,
            passphrase_ref=passphrase_ref,
        )

    async def import_bundle(
        self,
        ref: str,
        *,
        kind: str,
        name: str | None = None,
        mode: str = "merge",
        passphrase_ref: str | None = None,
        allow_persisted: bool = False,
    ) -> dict[str, object]:
        if mode not in _MODES:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "import mode must be merge or replace",
                details={"param": "mode", "allowed": sorted(_MODES)},
            )
        manifest, salt, nonce, ciphertext, encoded = split_bundle(self._store.read(ref))
        if manifest.kind != kind:
            raise PageHandError(
                ErrorCode.STATE_CORRUPT,
                "bundle kind does not match the requested import",
                details={"expected": kind, "found": manifest.kind},
            )
        key = self._kdf.derive(self._passphrase.resolve(passphrase_ref), salt)
        raw = self._cipher.open(key, nonce, ciphertext, aad=manifest_aad(encoded))
        payload = payload_object(raw)
        incoming = state_from_payload(payload)
        target_name = name or manifest.name
        existing = self._find(target_name)
        if existing is not None:
            existing.ensure_openable()
            # One guard for both import routes (page_storage and page_profile).
            assert_importable(self._profiles, existing, allow_persisted=allow_persisted)
        loaded = self._loaded_for(existing)
        merged = (
            incoming
            if mode == "replace" or loaded is None
            else merge_bundle(loaded.state, incoming)
        )
        enforce_budget(merged, self._budget)
        profile = existing or self._profiles.ensure(target_name)
        try:
            checkpoint = self._persist(profile, merged, loaded, payload)
        except BaseException:
            if existing is None:
                await self._discard(profile)
            raise
        audit_bundle(self._audit, "import", ref, manifest.kind, profile.profile_id)
        return {
            "profile": profile_payload(profile),
            "checkpoint_seq": checkpoint.seq,
            "kind": manifest.kind,
            "mode": mode,
            "counts": payload_counts(merged),
            "bundle": ref,
        }

    def read_manifest(self, ref: str) -> dict[str, object]:
        return read_bundle_manifest(self._store, ref)

    def _export(
        self,
        *,
        kind: str,
        profile: Profile,
        loaded: LoadedCheckpoint | None,
        include: list[str] | None,
        name: str | None,
        passphrase_ref: str | None,
    ) -> dict[str, object]:
        chosen = sorted(BUNDLE_INCLUDES) if include is None else include
        source = StorageState() if loaded is None else loaded.state
        require_carriers(source, chosen, explicit=include is not None)
        subset = state_subset(source, chosen)
        enforce_budget(subset, self._budget)
        manifest = BundleManifest(
            kind=kind,
            profile_id=profile.profile_id,
            name=profile.name,
            created_ms=self._clock.now_ms(),
            counts=payload_counts(subset),
            include=tuple(sorted(chosen)),
        )
        encoded = manifest_bytes(manifest)
        salt = self._kdf.new_salt()
        key = self._kdf.derive(self._passphrase.resolve(passphrase_ref), salt)
        payload = {
            "profile": profile_payload(profile),
            "state": state_payload(subset),
            "checkpoint": checkpoint_payload(loaded),
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        nonce, ciphertext = self._cipher.seal(key, raw.encode("utf-8"), aad=manifest_aad(encoded))
        blob = compose_bundle(manifest, salt=salt, nonce=nonce, ciphertext=ciphertext)
        if len(blob) > MAX_BUNDLE_BYTES:
            raise PageHandError(
                ErrorCode.STORAGE_TOO_LARGE,
                "bundle exceeds the size cap",
                details={"bytes": len(blob), "limit": MAX_BUNDLE_BYTES},
            )
        leaf = name or f"{self._ids.bundle()}-{profile.profile_id}.bin"
        written = self._store.write(leaf, blob)
        audit_bundle(self._audit, "export", written, kind, profile.profile_id)
        return {
            "bundle": written,
            "bytes": len(blob),
            "manifest": manifest.payload(),
            "kind": kind,
            "counts": payload_counts(subset),
        }

    def _load(self, profile_id: str) -> LoadedCheckpoint | None:
        service = self._state
        if service is None:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "state persistence is not configured",
                details={"reason": "no_state_backend"},
            )
        return service.load_checkpoint(profile_id, now_ms=self._clock.now_ms())

    def _find(self, name: str) -> Profile | None:
        try:
            return self._profiles.resolve_existing(profile_name=name)
        except PageHandError as exc:
            if exc.code is ErrorCode.PROFILE_NOT_FOUND:
                return None
            raise

    def _loaded_for(self, existing: Profile | None) -> LoadedCheckpoint | None:
        return None if existing is None else self._load(existing.profile_id)

    def _persist(
        self,
        profile: Profile,
        state_value: StorageState,
        loaded: LoadedCheckpoint | None,
        payload: Mapping[str, object],
    ) -> Checkpoint:
        service = self._state
        if service is None:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "state persistence is not configured",
                details={"reason": "no_state_backend"},
            )
        now = self._clock.now_ms()
        last_url, tabs = checkpoint_metadata(payload.get("checkpoint"), loaded)
        blob_epoch = checkpoint_auth_epoch(payload.get("checkpoint"), loaded)
        self._profiles.assert_auth_blob(profile.profile_id, blob_epoch)
        live = self._profiles.live_session(profile.profile_id)
        checkpoint = Checkpoint(
            seq=allocate_seq(
                stored_seq=0 if loaded is None else loaded.checkpoint.seq,
                session_seq=0 if live is None else live.checkpoint_seq,
            ),
            at_ms=now,
            last_url=last_url,
            tabs=tabs,
            consistent=True,
        )
        return service.persist(profile.profile_id, state_value, checkpoint, now_ms=now)

    async def _discard(self, profile: Profile) -> None:
        try:
            await self._profiles.delete(profile.profile_id, force=True)
        except PageHandError:
            return
        self._profiles.purge_tombstone(profile.profile_id)
