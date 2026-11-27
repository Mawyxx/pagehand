"""In-memory transport provider — the production per-profile policy owner.

A profile is the key; there is no module-level state and no global mutation.
Secret references are resolved once at set time through an injected resolver so
``status`` can return complete agent-visible values (ADR 0060); the resolver's
input and output never reach audit, logs or this module's ``repr``. Private key
bytes are never stored: only the jailed cert path and the ``key_ref``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from pagehand.domain.transport import origin_label, policy_for
from pagehand.domain.transport_bounds import TransportBounds
from pagehand.domain.transport_types import (
    BROWSER_CONTEXT_SCOPE,
    ApplyPlan,
    BasicAuthConfig,
    ClientCertConfig,
    PolitenessPolicy,
    ProxyConfig,
    TransportPolicy,
)

SecretResolver = Callable[[str], str | None]
KeyPathResolver = Callable[[str], str | None]


@dataclass(slots=True)
class _ProfileState:
    proxy: ProxyConfig | None = None
    client_cert: ClientCertConfig | None = None
    basic_auth: dict[str, BasicAuthConfig] = field(default_factory=dict)
    politeness: PolitenessPolicy = field(default_factory=PolitenessPolicy)
    counters: dict[str, int] = field(default_factory=dict)


class InMemoryTransportProvider:
    def __init__(
        self,
        *,
        bounds: TransportBounds | None = None,
        secret_resolver: SecretResolver | None = None,
        key_path_resolver: KeyPathResolver | None = None,
    ) -> None:
        self._bounds = bounds or TransportBounds()
        self._secret = secret_resolver
        self._key_path = key_path_resolver
        self._profiles: dict[str, _ProfileState] = {}

    # -- policy writes -----------------------------------------------------

    def set_proxy(self, profile_id: str, proxy: ProxyConfig) -> None:
        self._state(profile_id).proxy = proxy.with_password(
            self._resolve(proxy.password, proxy.password_ref)
        )

    def clear_proxy(self, profile_id: str) -> None:
        self._state(profile_id).proxy = None

    def set_client_cert(self, profile_id: str, cert: ClientCertConfig) -> None:
        self._state(profile_id).client_cert = cert

    def set_basic_auth(self, profile_id: str, auth: BasicAuthConfig) -> None:
        state = self._state(profile_id)
        state.basic_auth[auth.origin] = auth.with_password(
            self._resolve(auth.password, auth.password_ref)
        )

    def clear_basic_auth(self, profile_id: str, origin: str) -> int:
        state = self._state(profile_id)
        if origin == "all":
            removed = len(state.basic_auth)
            state.basic_auth.clear()
            return removed
        return 1 if state.basic_auth.pop(origin, None) is not None else 0

    def set_politeness(self, profile_id: str, policy: PolitenessPolicy) -> None:
        self._state(profile_id).politeness = policy

    def set_robots(
        self, profile_id: str, *, respect: bool, disallowed: tuple[str, ...]
    ) -> PolitenessPolicy:
        state = self._state(profile_id)
        state.politeness = state.politeness.with_robots(respect, disallowed)
        return state.politeness

    # -- reads -------------------------------------------------------------

    def policy(self, profile_id: str) -> TransportPolicy:
        state = self._state(profile_id)
        auth = tuple(state.basic_auth[key] for key in sorted(state.basic_auth))
        return policy_for(
            profile_id,
            proxy=state.proxy,
            client_cert=state.client_cert,
            basic_auth=auth,
            politeness=state.politeness,
        )

    def status(self, profile_id: str) -> dict[str, object]:
        policy = self.policy(profile_id)
        cert = policy.client_cert
        return {
            "scope": BROWSER_CONTEXT_SCOPE,
            "profile_id": profile_id,
            "proxy": None if policy.proxy is None else policy.proxy.to_dict(),
            "tls": {
                "client_cert": None if cert is None else cert.cert,
                "client_key_ref": None if cert is None else cert.key_ref,
                "ca_bundle": None if cert is None else cert.ca_bundle,
                "verify": True,
                "min_version": "TLSv1.2",
            },
            "basic_auth": {item.origin: item.to_dict() for item in policy.basic_auth},
            "politeness": policy.politeness.to_dict(counters=self.counters(profile_id)),
            "robots": {
                "respect_robots": policy.politeness.respect_robots,
                "disallowed_paths": list(policy.politeness.disallowed_paths),
            },
        }

    def apply(self, profile_id: str, *, origin: str | None = None) -> ApplyPlan:
        """Project the policy onto Playwright context options honestly.

        An existing context cannot accept a proxy or ``http_credentials``; the
        plan reports ``requires_new_context`` instead of pretending it applied.
        """
        policy = self.policy(profile_id)
        options: dict[str, object] = {}
        unsupported: list[str] = []
        if policy.proxy is not None:
            options["proxy"] = self._proxy_options(policy.proxy, unsupported)
        self._auth_options(policy, origin, options, unsupported)
        self._cert_options(policy.client_cert, origin, options, unsupported)
        return ApplyPlan(
            scope=BROWSER_CONTEXT_SCOPE,
            context_options=options,
            requires_new_context=bool(options),
            unsupported=tuple(unsupported),
        )

    def note_request(self, profile_id: str, url: str) -> str | None:
        label = origin_label(url)
        if not label:
            return None
        counters = self._state(profile_id).counters
        if label not in counters and len(counters) >= self._bounds.counters_cap:
            return None
        counters[label] = counters.get(label, 0) + 1
        return label

    def counters(self, profile_id: str) -> dict[str, int]:
        return dict(self._state(profile_id).counters)

    # -- internals ---------------------------------------------------------

    def _state(self, profile_id: str) -> _ProfileState:
        return self._profiles.setdefault(profile_id, _ProfileState())

    def _resolve(self, value: str | None, ref: str | None) -> str | None:
        if value is not None or ref is None or self._secret is None:
            return value
        try:
            return self._secret(ref)
        except KeyError:
            return None

    def _proxy_options(self, proxy: ProxyConfig, unsupported: list[str]) -> dict[str, object]:
        options: dict[str, object] = {
            "server": proxy.server,
            "bypass": ",".join(proxy.bypass),
        }
        if proxy.username is not None:
            if proxy.password is None:
                unsupported.append("proxy_credentials_unresolved")
            else:
                options["username"] = proxy.username
                options["password"] = proxy.password
        return options

    def _auth_options(
        self,
        policy: TransportPolicy,
        origin: str | None,
        options: dict[str, object],
        unsupported: list[str],
    ) -> None:
        if not policy.basic_auth:
            return
        selected = policy.auth_for(origin) if origin else None
        if selected is None and len(policy.basic_auth) == 1 and origin is None:
            selected = policy.basic_auth[0]
        if selected is None:
            unsupported.append("multiple_basic_origins")
            return
        if selected.password is None:
            unsupported.append("basic_auth_credentials_unresolved")
            return
        options["http_credentials"] = {
            "origin": selected.origin,
            "username": selected.username,
            "password": selected.password,
            "send": "always",
        }

    def _cert_options(
        self,
        cert: ClientCertConfig | None,
        origin: str | None,
        options: dict[str, object],
        unsupported: list[str],
    ) -> None:
        if cert is None:
            return
        key_path = None if self._key_path is None else self._key_path(cert.key_ref)
        if key_path is None:
            unsupported.append("client_certificate_key_path_unresolved")
        if origin is None:
            unsupported.append("client_certificate_origin_unspecified")
        if key_path is None or origin is None:
            return
        options["client_certificates"] = [
            {"origin": origin, "certPath": cert.cert, "keyPath": key_path}
        ]


__all__ = ["InMemoryTransportProvider", "KeyPathResolver", "SecretResolver"]
