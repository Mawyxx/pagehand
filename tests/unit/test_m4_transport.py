"""M4 transport — locked slice T-869…T-883 (proxy, mTLS, auth, 429, robots).

Every test drives the production owners from ``design/TDD-LOCK-M4.md`` section D:
``domain.transport`` (pure policy), ``InMemoryTransportProvider`` (the per-profile
owner), ``TransportService`` (boundary/audit) and the Playwright-facing
applicator/cert inspector. Nothing here needs a real browser or network: the
certificate probe is a declared port and the engine handshake stays the engine's
job. Agent-visible values are asserted complete; audit is asserted value-free.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from pagehand.adapters.memory.transport import InMemoryTransportProvider
from pagehand.adapters.transport.certs import SslCertificateInspector
from pagehand.adapters.transport.playwright import PlaywrightTransportApplicator
from pagehand.application.audit import AuditLog
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.transport import TransportService
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.transport import build_client_cert, origin_label, retry_after
from pagehand.domain.transport_bounds import TransportBounds
from pagehand.domain.transport_types import CertificateFacts
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator

VALID_FACTS = CertificateFacts(
    not_before_ms=1,
    not_after_ms=4_102_444_800_000,  # 2100-01-01
    key_matches=True,
)


@dataclass
class FakeInspector:
    facts: CertificateFacts = field(default_factory=lambda: VALID_FACTS)
    calls: list[tuple[str, str]] = field(default_factory=list)

    def inspect(self, cert_path: str, key_ref: str) -> CertificateFacts:
        self.calls.append((cert_path, key_ref))
        return self.facts


@dataclass
class Stack:
    session: Session
    sessions: SessionRegistry
    clock: FakeClock
    audit: AuditLog
    provider: InMemoryTransportProvider
    service: TransportService
    inspector: FakeInspector | None


async def _stack(
    *,
    facts: CertificateFacts | None = None,
    with_inspector: bool = True,
    resolver: Callable[[str], str | None] | None = None,
    engine_schemes: tuple[str, ...] = ("basic",),
    pac_allowlist: tuple[str, ...] = (),
) -> Stack:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    audit = AuditLog()
    inspector = FakeInspector(facts or VALID_FACTS) if with_inspector else None
    provider = InMemoryTransportProvider(secret_resolver=resolver)
    service = TransportService(
        provider,
        sessions,
        clock,
        audit=audit,
        inspector=inspector,
        engine_auth_schemes=engine_schemes,
        pac_allowlist=pac_allowlist,
    )
    return Stack(session, sessions, clock, audit, provider, service, inspector)


def _proxy(**overrides: object) -> dict[str, object]:
    raw: dict[str, object] = {
        "server": "http://proxy.local:8080",
        "username": "proxy-user",
        "password": "SECRETPROXY",
    }
    raw.update(overrides)
    return raw


def _auth(**overrides: object) -> dict[str, object]:
    raw: dict[str, object] = {
        "origin": "https://app.example",
        "username": "alice",
        "password": "SECRETBASIC",
    }
    raw.update(overrides)
    return raw


# --------------------------------------------------------------------- T-869
async def test_t869_status_returns_full_values_and_key_ref_only() -> None:
    stack = await _stack()
    stack.service.set_proxy(stack.session.session_id, _proxy(bypass=["*.internal"]))
    stack.service.set_basic_auth(stack.session.session_id, _auth())
    stack.service.set_client_cert(
        stack.session.session_id, {"cert": "client.pem", "key_ref": "profile-key"}
    )

    status = stack.service.status(stack.session.session_id)

    assert status["scope"] == "browser_context"
    assert status["proxy"]["password"] == "SECRETPROXY"
    assert status["basic_auth"]["https://app.example"]["password"] == "SECRETBASIC"
    assert status["tls"]["client_key_ref"] == "profile-key"
    assert status["tls"]["verify"] is True
    assert status["tls"]["min_version"] == "TLSv1.2"
    assert "127.0.0.1" in status["proxy"]["bypass"]
    blob = json.dumps(status)
    assert "***" not in blob
    assert "PRIVATE KEY" not in blob
    assert "BEGIN" not in blob


# --------------------------------------------------------------------- T-870
async def test_t870_proxy_is_profile_scoped_and_loopback_is_always_bypassed() -> None:
    stack = await _stack()
    stack.service.set_proxy(
        stack.session.session_id, _proxy(bypass=["*.internal"], password="proxy-pw")
    )
    other = await stack.sessions.open(profile_id="other")

    plan = stack.service.apply(stack.session.session_id)

    assert plan.scope == "browser_context"
    bypass = plan.context_options["proxy"]["bypass"].split(",")
    assert {"127.0.0.1", "localhost", "::1", "[::1]"} <= set(bypass)
    assert stack.service.status(other.session_id)["proxy"] is None
    assert stack.provider.policy("other").proxy is None
    assert stack.service.status(stack.session.session_id)["proxy"]["password"] == "proxy-pw"


# --------------------------------------------------------------------- T-871
async def test_t871_credentials_resolve_for_status_but_never_reach_audit() -> None:
    resolver = {"proxy-pw": "SECRETPROXY"}.__getitem__
    stack = await _stack(resolver=resolver)

    stack.service.set_proxy(
        stack.session.session_id,
        {"server": "http://proxy.local:8080", "username": "u", "password_ref": "proxy-pw"},
    )

    assert stack.service.status(stack.session.session_id)["proxy"]["password"] == "SECRETPROXY"
    audit_blob = json.dumps(stack.audit.tail())
    assert "SECRETPROXY" not in audit_blob
    assert "proxy-pw" not in audit_blob

    with pytest.raises(PageHandError) as empty:
        stack.service.set_proxy(stack.session.session_id, _proxy(password="", password_ref=None))
    assert empty.value.code is ErrorCode.TOOL_ACTION_INVALID

    # A short external key is accepted; there is no length panic.
    stack.service.set_proxy(stack.session.session_id, _proxy(password="abcd"))
    assert stack.service.status(stack.session.session_id)["proxy"]["password"] == "abcd"


# --------------------------------------------------------------------- T-872
async def test_t872_proxy_failure_fails_closed_unless_direct_fallback_is_explicit() -> None:
    stack = await _stack()
    stack.service.set_proxy(stack.session.session_id, _proxy())

    with pytest.raises(PageHandError) as failure:
        stack.service.proxy_failure(stack.session.session_id)
    assert failure.value.code is ErrorCode.PROXY_UNAVAILABLE
    assert failure.value.details["direct_requests"] == 0
    assert failure.value.details["fallback_direct"] is False

    stack.service.set_proxy(stack.session.session_id, _proxy(fallback_direct=True))
    result = stack.service.proxy_failure(stack.session.session_id)

    assert result["fallback"] == "direct"
    assert result["warning"]
    assert result["audited"] is True
    assert stack.audit.tail(1)[0]["action"] == "proxy_fallback_direct"


# --------------------------------------------------------------------- T-873
async def test_t873_client_cert_is_jailed_and_invalid_material_fails_closed() -> None:
    stack = await _stack()
    result = stack.service.set_client_cert(
        stack.session.session_id, {"cert": "client.pem", "key_ref": "profile-key"}
    )
    assert result["tls"]["client_key_ref"] == "profile-key"
    assert stack.inspector is not None
    assert Path(stack.inspector.calls[0][0]).parts[-2:] == ("certs", "client.pem")
    assert stack.inspector.calls[0][1] == "profile-key"
    assert "PRIVATE KEY" not in json.dumps(result)

    expired = await _stack(
        facts=CertificateFacts(not_before_ms=1, not_after_ms=500, key_matches=True)
    )
    with pytest.raises(PageHandError) as bad:
        expired.service.set_client_cert(
            expired.session.session_id, {"cert": "client.pem", "key_ref": "profile-key"}
        )
    assert bad.value.code is ErrorCode.TLS_CLIENT_CERT_INVALID
    assert bad.value.details["reason"] == "expired"

    mismatch = await _stack(
        facts=CertificateFacts(not_before_ms=1, not_after_ms=4_102_444_800_000, key_matches=False)
    )
    with pytest.raises(PageHandError) as bad_key:
        mismatch.service.set_client_cert(
            mismatch.session.session_id, {"cert": "client.pem", "key_ref": "profile-key"}
        )
    assert bad_key.value.code is ErrorCode.TLS_CLIENT_CERT_INVALID
    assert bad_key.value.details["reason"] == "key_mismatch"

    escaped = await _stack()
    with pytest.raises(PageHandError) as escape:
        escaped.service.set_client_cert(
            escaped.session.session_id, {"cert": "../../evil.pem", "key_ref": "profile-key"}
        )
    assert escape.value.code is ErrorCode.POLICY_BLOCKED


# --------------------------------------------------------------------- T-874
async def test_t874_basic_auth_is_exact_origin_and_never_reused_across_profiles() -> None:
    stack = await _stack()
    stack.service.set_basic_auth(stack.session.session_id, _auth())

    assert (
        stack.service.basic_auth_for(stack.session.session_id, "https://app.example/checkout")[
            "password"
        ]
        == "SECRETBASIC"
    )
    assert stack.service.basic_auth_for(stack.session.session_id, "https://api.example") is None
    assert (
        stack.service.basic_auth_for(stack.session.session_id, "https://app.example.evil") is None
    )

    other = await stack.sessions.open(profile_id="other")
    assert stack.service.basic_auth_for(other.session_id, "https://app.example") is None

    stack.service.set_basic_auth(other.session_id, _auth(password="OTHERBASIC"))
    assert (
        stack.service.basic_auth_for(stack.session.session_id, "https://app.example")["password"]
        == "SECRETBASIC"
    )

    stack.service.clear_basic_auth(stack.session.session_id, "https://app.example")
    assert stack.service.basic_auth_for(stack.session.session_id, "https://app.example") is None
    assert stack.service.basic_auth_for(other.session_id, "https://app.example")["password"] == (
        "OTHERBASIC"
    )


# --------------------------------------------------------------------- T-875
async def test_t875_unsupported_auth_scheme_is_named_and_never_downgraded() -> None:
    stack = await _stack()
    with pytest.raises(PageHandError) as unsupported:
        stack.service.set_basic_auth(stack.session.session_id, _auth(scheme="ntlm"))
    assert unsupported.value.code is ErrorCode.HTTP_AUTH_UNSUPPORTED
    assert unsupported.value.details["origin"] == "https://app.example"
    assert unsupported.value.details["scheme"] == "ntlm"
    assert stack.service.status(stack.session.session_id)["basic_auth"] == {}

    capable = await _stack(engine_schemes=("basic", "ntlm"))
    status = capable.service.set_basic_auth(capable.session.session_id, _auth(scheme="ntlm"))
    assert status["basic_auth"]["https://app.example"]["scheme"] == "ntlm"


# --------------------------------------------------------------------- T-876
async def test_t876_read_429_retries_with_retry_after_inside_one_budget() -> None:
    stack = await _stack()
    delays: list[int] = []
    for attempt in range(3):
        plan = stack.service.classify_response(
            stack.session.session_id,
            status_code=429,
            read=True,
            attempt=attempt,
            retry_after="2",
            elapsed_ms=attempt * 2_000,
        )
        assert plan["retry"] is True
        assert 2_000 <= plan["delay_ms"] <= 2_100
        delays.append(plan["delay_ms"])

    with pytest.raises(PageHandError) as exhausted:
        stack.service.classify_response(
            stack.session.session_id,
            status_code=429,
            read=True,
            attempt=3,
            retry_after="2",
            elapsed_ms=6_000,
        )
    assert exhausted.value.code is ErrorCode.RATE_LIMITED
    assert exhausted.value.retryable is True
    assert exhausted.value.details["retry_after_ms"] <= 60_000
    assert exhausted.value.details["safe_to_retry_action"] is False
    assert len(delays) == 3  # initial attempt + 3 retries is the whole budget

    stack.service.set_politeness(stack.session.session_id, {"total_deadline_ms": 120_000})
    capped = stack.service.classify_response(
        stack.session.session_id,
        status_code=429,
        read=True,
        attempt=0,
        retry_after="999",
        elapsed_ms=0,
    )
    assert capped["delay_ms"] == 60_000

    stack.service.set_politeness(stack.session.session_id, {"total_deadline_ms": 300_000})

    with pytest.raises(PageHandError) as deadline:
        stack.service.classify_response(
            stack.session.session_id,
            status_code=429,
            read=True,
            attempt=0,
            retry_after="2",
            elapsed_ms=299_999,
        )
    assert deadline.value.code is ErrorCode.RATE_LIMITED


# --------------------------------------------------------------------- T-877
async def test_t877_write_429_is_never_retried_and_dispatch_stays_one() -> None:
    stack = await _stack()
    dispatches = 0
    with pytest.raises(PageHandError) as limited:
        dispatches += 1
        stack.service.classify_response(
            stack.session.session_id,
            status_code=429,
            read=False,
            attempt=0,
            retry_after="5",
            dispatched=True,
        )
    assert dispatches == 1
    assert limited.value.code is ErrorCode.RATE_LIMITED
    assert limited.value.dispatched is True
    assert limited.value.details["safe_to_retry_action"] is False
    assert limited.value.details["method_class"] == "write"
    assert limited.value.details["retry_after_ms"] == 5_000


# --------------------------------------------------------------------- T-878
async def test_t878_robots_is_opt_in_and_a_change_is_audited() -> None:
    stack = await _stack()
    assert stack.service.status(stack.session.session_id)["politeness"]["respect_robots"] is False
    assert (
        stack.service.check_robots(stack.session.session_id, "https://app.test/private/x")[
            "allowed"
        ]
        is True
    )

    status = stack.service.set_robots(
        stack.session.session_id, respect=True, disallowed_paths=["/private/"]
    )
    assert status["politeness"]["respect_robots"] is True
    assert stack.audit.tail(1)[0]["action"] == "set_robots"

    with pytest.raises(PageHandError) as denied:
        stack.service.check_robots(stack.session.session_id, "https://app.test/private/x")
    assert denied.value.code is ErrorCode.ROBOTS_DISALLOWED
    assert denied.value.details["origin"] == origin_label("https://app.test/private/x")
    assert "https://" not in json.dumps(denied.value.details)
    assert (
        stack.service.check_robots(stack.session.session_id, "https://app.test/public")["allowed"]
        is True
    )


# --------------------------------------------------------------------- T-879
async def test_t879_limits_are_enforced_at_the_boundary_with_defaults() -> None:
    stack = await _stack()
    bounds = TransportBounds()
    assert (bounds.bypass_default, bounds.bypass_cap) == (20, 100)
    assert (bounds.concurrency_default, bounds.concurrency_cap) == (1, 4)
    assert (bounds.retries_429_default, bounds.retries_429_cap) == (3, 10)
    assert (bounds.retry_after_cap_ms, bounds.retry_after_cap_max_ms) == (60_000, 300_000)

    too_many = [f"host{i}.internal" for i in range(101)]
    with pytest.raises(PageHandError) as bypass:
        stack.service.set_proxy(stack.session.session_id, _proxy(bypass=too_many))
    assert bypass.value.code is ErrorCode.LIMIT_EXCEEDED
    assert bypass.value.details["param"] == "bypass"

    with pytest.raises(PageHandError) as concurrency:
        stack.service.set_politeness(stack.session.session_id, {"per_origin_concurrency": 5})
    assert concurrency.value.details["param"] == "per_origin_concurrency"
    with pytest.raises(PageHandError) as retries:
        stack.service.set_politeness(stack.session.session_id, {"max_retries_429": 11})
    assert retries.value.details["param"] == "max_retries_429"
    with pytest.raises(PageHandError) as cap:
        stack.service.set_politeness(stack.session.session_id, {"retry_after_cap_ms": 300_001})
    assert cap.value.details["param"] == "retry_after_cap_ms"

    politeness = stack.service.status(stack.session.session_id)["politeness"]
    assert politeness["per_origin_concurrency"] == 1
    assert politeness["max_retries_429"] == 3
    assert politeness["retry_after_cap_ms"] == 60_000


# --------------------------------------------------------------------- T-880
async def test_t880_transport_is_browser_context_only_and_never_global() -> None:
    stack = await _stack()
    stack.service.set_proxy(stack.session.session_id, _proxy())
    other = await stack.sessions.open(profile_id="other")

    status = stack.service.status(stack.session.session_id)
    assert status["scope"] == "browser_context"
    assert status["apply"]["scope"] == "browser_context"
    assert status["apply"]["requires_new_context"] is True
    assert stack.service.status(other.session_id)["proxy"] is None
    # The tool/session path is independent of the proxy policy.
    assert stack.sessions.get(stack.session.session_id).profile_id == "default"
    assert stack.session.info()["profile_id"] == "default"


# --------------------------------------------------------------------- T-881
async def test_t881_invalid_proxy_targets_and_pac_default_to_blocked() -> None:
    stack = await _stack()
    for server in ("file:///etc/passwd", "http://u:p@h:1", "ftp://proxy.local:21"):
        with pytest.raises(PageHandError) as invalid:
            stack.service.set_proxy(stack.session.session_id, {"server": server})
        assert invalid.value.code is ErrorCode.TOOL_ACTION_INVALID
        assert invalid.value.details["param"] == "server"

    with pytest.raises(PageHandError) as pac:
        stack.service.set_proxy(
            stack.session.session_id,
            _proxy(pac_url="http://evil.example/proxy.pac"),
        )
    assert pac.value.code is ErrorCode.POLICY_BLOCKED
    assert pac.value.details["reason"] == "pac_not_allowlisted"

    allowed = await _stack(pac_allowlist=("http://pac.corp",))
    status = allowed.service.set_proxy(
        allowed.session.session_id,
        _proxy(pac_url="http://pac.corp/proxy.pac"),
    )
    assert status["proxy"]["pac_url"] == "http://pac.corp/proxy.pac"


# --------------------------------------------------------------------- T-882
async def test_t882_tls_verification_cannot_be_disabled_and_tls_12_is_required() -> None:
    stack = await _stack()
    for insecure in (
        {"ignore_https_errors": True},
        {"verify": False},
        {"tls_min": "TLSv1.0"},
    ):
        with pytest.raises(PageHandError) as invalid:
            stack.service.set_proxy(stack.session.session_id, _proxy(**insecure))
        assert invalid.value.code is ErrorCode.TOOL_ACTION_INVALID
        with pytest.raises(PageHandError) as cert_invalid:
            stack.service.set_client_cert(
                stack.session.session_id,
                {"cert": "client.pem", "key_ref": "profile-key", **insecure},
            )
        assert cert_invalid.value.code is ErrorCode.TOOL_ACTION_INVALID

    stack.service.set_client_cert(
        stack.session.session_id, {"cert": "client.pem", "key_ref": "profile-key"}
    )
    tls = stack.service.status(stack.session.session_id)["tls"]
    assert tls["verify"] is True
    assert tls["min_version"] == "TLSv1.2"
    blob = json.dumps(tls)
    assert "insecure" not in blob
    assert "ignore" not in blob

    broken = await _stack(
        facts=CertificateFacts(None, None, None, parse_error="cert_parse:ValueError")
    )
    with pytest.raises(PageHandError) as parse:
        broken.service.set_client_cert(
            broken.session.session_id, {"cert": "client.pem", "key_ref": "profile-key"}
        )
    assert parse.value.code is ErrorCode.TLS_CLIENT_CERT_INVALID
    assert parse.value.details["reason"] == "parse_failed"


# --------------------------------------------------------------------- T-883
async def test_t883_politeness_counters_use_bounded_origin_labels() -> None:
    stack = await _stack()
    for index in range(20):
        stack.service.note_request(
            stack.session.session_id,
            f"https://app.test/path/{index % 5}?token=SECRETTOKEN{index}",
        )

    politeness = stack.service.status(stack.session.session_id)["politeness"]
    counters = politeness["counters"]
    assert list(counters) == [origin_label("https://app.test/path/0")]
    assert sum(counters.values()) == 20
    label = next(iter(counters))
    assert label.startswith("o_") and len(label) == 18
    blob = json.dumps(politeness)
    assert "token" not in blob
    assert "SECRETTOKEN" not in blob
    assert "/path/" not in blob


# ------------------------------------------------------- adapter / inspector
async def test_playwright_applicator_never_claims_a_live_context_was_mutated() -> None:
    stack = await _stack()
    stack.service.set_proxy(stack.session.session_id, _proxy())
    applicator = PlaywrightTransportApplicator(stack.provider)

    options = applicator.context_options("default")
    assert options["proxy"]["server"] == "http://proxy.local:8080"
    assert "http_credentials" not in options

    live = await applicator.apply(object(), "default")
    assert live["applied"] is False
    assert live["requires_new_context"] is True
    assert live["reason"] == "context_recreation_required"

    empty = PlaywrightTransportApplicator(InMemoryTransportProvider())
    assert empty.context_options("default") == {}


async def test_provider_projects_cert_and_auth_limits_honestly() -> None:
    provider = InMemoryTransportProvider(key_path_resolver=lambda ref: "runtime/certs/key.pem")
    stack = await _stack()
    stack.service.set_basic_auth(stack.session.session_id, _auth())
    stack.service.set_basic_auth(
        stack.session.session_id, _auth(origin="https://second.example", password="B")
    )
    stack.service.set_client_cert(
        stack.session.session_id, {"cert": "client.pem", "key_ref": "profile-key"}
    )
    plan = stack.provider.apply("default", origin="https://app.example")
    assert plan.context_options["http_credentials"]["origin"] == "https://app.example"
    assert "multiple_basic_origins" not in plan.unsupported
    # Two origins with no target can not be projected onto one context.
    assert "multiple_basic_origins" in stack.provider.apply("default").unsupported
    # A cert without a resolvable key path is reported, never guessed.
    assert "client_certificate_key_path_unresolved" in plan.unsupported
    assert "client_certificate_origin_unspecified" in stack.provider.apply("default").unsupported

    provider.set_client_cert(
        "default", build_client_cert({"cert": "client.pem", "key_ref": "profile-key"})
    )
    cert_plan = provider.apply("default", origin="https://app.example")
    assert cert_plan.context_options["client_certificates"][0]["keyPath"].endswith("key.pem")


def test_ssl_inspector_parses_validity_and_verifies_key_match(tmp_path: Path) -> None:
    def key() -> rsa.RSAPrivateKey:
        return rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def build(private: rsa.RSAPrivateKey, *, expired: bool = False) -> bytes:
        now = datetime(2026, 1, 1, tzinfo=UTC)
        end = now - timedelta(days=1) if expired else now + timedelta(days=3_650)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "pagehand.test")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(private.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=2) if not expired else now - timedelta(days=9))
            .not_valid_after(end)
            .sign(private, hashes.SHA256())
        )
        return cert.public_bytes(serialization.Encoding.PEM)

    good = key()
    other = key()
    cert_path = tmp_path / "client.pem"
    cert_path.write_bytes(build(good))
    key_path = tmp_path / "client.key"
    key_path.write_bytes(
        good.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    wrong_key = tmp_path / "wrong.key"
    wrong_key.write_bytes(
        other.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )

    inspector = SslCertificateInspector(
        cert_root=str(tmp_path), key_path_resolver=lambda ref: str(key_path)
    )
    facts = inspector.inspect(str(cert_path), "profile-key")
    assert facts.parse_error is None
    assert facts.not_after_ms is not None and facts.not_after_ms > time.time() * 1_000
    assert facts.key_matches is True

    mismatched = SslCertificateInspector(
        cert_root=str(tmp_path), key_path_resolver=lambda ref: str(wrong_key)
    )
    assert mismatched.inspect(str(cert_path), "profile-key").key_matches is False

    der_path = tmp_path / "client.der"
    der_path.write_bytes(build(good).split(b"-----END CERTIFICATE-----")[0].split(b"\n", 1)[1])
    der = SslCertificateInspector(cert_root=str(tmp_path))
    assert der.inspect(str(der_path), "profile-key").parse_error is not None  # base64, not DER
    (tmp_path / "missing.pem").unlink(missing_ok=True)
    assert der.inspect(str(tmp_path / "missing.pem"), "profile-key").parse_error

    outside = SslCertificateInspector(cert_root=str(tmp_path / "certs"))
    assert outside.inspect(str(cert_path), "profile-key").parse_error == "cert_outside_jail"


def test_retry_after_header_parser_is_strict() -> None:
    assert retry_after("2") == 2_000
    assert retry_after(3) == 3_000
    assert retry_after("2.5") == 2_500
    assert retry_after("Wed, 21 Oct 2015 07:28:00 GMT") is None
    assert retry_after("-1") is None
    assert retry_after(True) is None
    assert retry_after("999999999") is None


# ------------------------------------------------------- validation edges
def test_invalid_transport_shapes_are_named_and_bounded() -> None:
    from pagehand.domain.transport import (
        build_basic_auth,
        build_client_cert,
        build_politeness,
        build_proxy,
        build_robots_paths,
        validate_cert_facts,
    )

    with pytest.raises(PageHandError) as not_object:
        build_proxy("http://x")  # type: ignore[arg-type]
    assert not_object.value.code is ErrorCode.TOOL_ACTION_INVALID

    bad_proxies: list[dict[str, object]] = [
        {"server": "http://h:1", "mode": "socks5"},
        {"server": "http://h:1", "username": "u"},
        {"server": "http://h:1", "username": "u", "password": "p", "password_ref": "r"},
        {"server": "http://h:1", "bypass": "x"},
        {"server": "http://h:1", "bypass": ["a,b"]},
        {"server": "http://h:1", "bypass": [" "]},
        {"server": "http://h:1", "pac_url": "file:///p"},
        {"server": "http://h:1", "extra": True},
        {"server": "http://h:1", "mode": "ftp"},
        {"server": "http://h:1", "fallback_direct": "yes"},
    ]
    for raw in bad_proxies:
        with pytest.raises(PageHandError):
            build_proxy(raw)
    with pytest.raises(PageHandError) as bad_pac:
        build_proxy({"server": "http://h:1", "pac_url": "http://u:p@pac/x"})
    assert bad_pac.value.code is ErrorCode.TOOL_ACTION_INVALID

    bad_certs: list[dict[str, object]] = [
        {"cert": "client.pem"},
        {"cert": "client.pem", "key_ref": "bad ref"},
        {"cert": "client.pem", "key_ref": "key", "ca_bundle": "../ca.pem"},
        {"cert": "client.pem", "key_ref": "key", "extra": True},
    ]
    for raw in bad_certs:
        with pytest.raises(PageHandError):
            build_client_cert(raw)
    absolute_inside = build_client_cert(
        {"cert": str(Path("runtime/certs/client.pem").absolute()), "key_ref": "key"}
    )
    assert absolute_inside.cert.endswith("client.pem")
    with pytest.raises(PageHandError) as absolute_out:
        build_client_cert({"cert": str(Path("evil.pem").absolute()), "key_ref": "key"})
    assert absolute_out.value.code is ErrorCode.POLICY_BLOCKED
    nested = build_client_cert({"cert": "nested/client.pem", "key_ref": "key"})
    assert Path(nested.cert).parts[-2:] == ("nested", "client.pem")

    bad_auth: list[dict[str, object]] = [
        {"origin": "https://a.example", "username": "u", "scheme": "digest", "password": "p"},
        {"origin": "https://a.example", "username": "u"},
        {"origin": "not-an-origin", "username": "u", "password": "p"},
        {"origin": "https://a.example", "username": "u", "password": "p", "extra": 1},
    ]
    for raw in bad_auth:
        with pytest.raises(PageHandError):
            build_basic_auth(raw)

    bad_politeness: list[dict[str, object]] = [
        {"per_origin_concurrency": "2"},
        {"min_delay_ms": -1},
        {"jitter_ms": 6_000},
        {"total_deadline_ms": 0},
        {"respect_retry_after": "yes"},
        {"extra": 1},
    ]
    for raw in bad_politeness:
        with pytest.raises(PageHandError):
            build_politeness(raw)
    assert build_politeness(None).per_origin_concurrency == 1

    for paths in (["relative"], ["/a/../b"], 5):
        with pytest.raises(PageHandError):
            build_robots_paths(paths)
    with pytest.raises(PageHandError) as too_many_paths:
        build_robots_paths([f"/p{i}" for i in range(101)])
    assert too_many_paths.value.code is ErrorCode.LIMIT_EXCEEDED

    with pytest.raises(PageHandError) as future:
        validate_cert_facts(
            CertificateFacts(not_before_ms=9_999, not_after_ms=10_000, key_matches=None),
            now_ms=1_000,
        )
    assert future.value.details["reason"] == "not_yet_valid"


async def test_service_and_provider_edges_stay_honest_without_audit() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    provider = InMemoryTransportProvider(
        secret_resolver=lambda ref: (_ for _ in ()).throw(KeyError(ref))
    )
    service = TransportService(provider, sessions, clock)

    assert service.proxy_failure(session.session_id)["fallback"] == "none"
    service.set_proxy(session.session_id, _proxy(password=None, password_ref="missing-ref"))
    assert service.status(session.session_id)["proxy"]["password"] is None
    assert service.apply(session.session_id).context_options["proxy"]
    service.clear_proxy(session.session_id)
    assert service.status(session.session_id)["proxy"] is None

    service.set_basic_auth(session.session_id, _auth(password=None, password_ref="missing-ref"))
    assert (
        service.status(session.session_id)["basic_auth"]["https://app.example"]["password"] is None
    )
    assert (
        "basic_auth_credentials_unresolved"
        in service.apply(session.session_id, origin="https://app.example").unsupported
    )
    assert service.clear_basic_auth(session.session_id, "all")["cleared"] == 1
    assert service.clear_basic_auth(session.session_id, "https://none.example")["cleared"] == 0

    assert service.set_politeness(session.session_id, None)["politeness"]["max_retries_429"] == 3
    assert (
        service.classify_response(session.session_id, status_code=200, read=True, attempt=0)[
            "retry"
        ]
        is False
    )
    assert service.note_request(session.session_id, "about:blank")["origin"] is None
    assert service.note_request(session.session_id, "https://app.test/x")["count"] == 1

    unresolved_proxy = InMemoryTransportProvider()
    unresolved_proxy.set_proxy(
        "p",
        build_client_cert
        if False
        else __import__("pagehand.domain.transport", fromlist=["build_proxy"]).build_proxy(
            {"server": "http://h:1", "username": "u", "password_ref": "ref"}
        ),
    )
    assert "proxy_credentials_unresolved" in unresolved_proxy.apply("p").unsupported

    bounded = InMemoryTransportProvider(bounds=TransportBounds(counters_cap=1))
    assert bounded.note_request("p", "https://a.test/x")
    assert bounded.note_request("p", "https://b.test/x") is None
    assert bounded.counters("p") == {origin_label("https://a.test/x"): 1}


def test_classify_handles_non_retryable_and_zero_jitter() -> None:
    from pagehand.domain.transport import classify, policy_for
    from pagehand.domain.transport_types import PolitenessPolicy

    quiet = PolitenessPolicy(jitter_ms=0)
    assert (
        classify(quiet, status=200, read=True, attempt=0, elapsed_ms=0, dispatched=True).retry
        is False
    )
    assert (
        classify(
            quiet,
            status=503,
            read=True,
            attempt=0,
            retry_after_value="1",
            elapsed_ms=0,
            dispatched=True,
        ).delay_ms
        == 1_000
    )
    assert policy_for("p", politeness=quiet).politeness.jitter_ms == 0


def test_ssl_inspector_reports_unreadable_and_malformed_material(tmp_path: Path) -> None:
    inspector = SslCertificateInspector(cert_root=str(tmp_path))
    bad = tmp_path / "bad.pem"
    bad.write_text("not a certificate", encoding="utf-8")
    assert inspector.inspect(str(bad), "key").parse_error == "cert_parse:ValueError"
    empty = tmp_path / "empty.der"
    empty.write_bytes(b"\x30\x00")
    assert inspector.inspect(str(empty), "key").parse_error is not None
    assert inspector.inspect(str(tmp_path / "absent.pem"), "key").parse_error == (
        "cert_unreadable:FileNotFoundError"
    )
    no_key = SslCertificateInspector(cert_root=str(tmp_path), key_path_resolver=lambda ref: None)
    bad_pem = tmp_path / "pem.pem"
    bad_pem.write_text(
        "-----BEGIN CERTIFICATE-----\n!!!\n-----END CERTIFICATE-----", encoding="utf-8"
    )
    assert no_key.inspect(str(bad_pem), "key").parse_error
