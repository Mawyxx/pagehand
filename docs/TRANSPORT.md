# TRANSPORT — proxy, TLS client certs, HTTP auth, politeness

**Status:** design (M4 implemented 2026-11-26; see `API-M4.md`) · **Tier:** PRIME+ · **SSOT for:** per-profile proxy, client certs,
Basic/NTLM auth, per-origin politeness/rate-limit, 429/Retry-After behavior.

A long-lived agent must work behind corporate proxies, with client certificates, and must
not hammer a site. These are transport concerns, separate from page semantics.

---

## 0. Tool surface

`page_transport` is the agent-facing owner (`NETWORK.md` §5). It is part of the `network`
toolset, not `core`.

| Action | Scope |
|---|---|
| `status` | full view: proxy (resolved password), cert path/`key_ref`, auth origins (resolved Basic password), politeness, robots |
| `set_proxy` / `clear_proxy` | per-profile proxy; values or `password_ref` |
| `set_client_cert` | jailed cert path + `key_ref`; fail-closed validation |
| `set_basic_auth` / `clear_basic_auth` | exact origin + username + value/`password_ref` |

Politeness and robots are profile policy, not per-call flags. They are set at profile
configuration and reported by `status`; the agent cannot silently widen them mid-session.
`status` returns proxy and Basic-auth values in full; private key material is never
dereferenced (it stays a jailed file/`key_ref`). The agent-visible view is complete by
design (`ADR 0060`); operator logs/audit/evidence remain value-free.

---

## 1. Proxy

Per profile:

```json
{"proxy": {"server": "http://proxy.corp:8080", "username": "…", "password_ref": "proxy-pw",
           "bypass": ["127.0.0.1", "localhost", "*.internal"],
           "mode": "http|socks5"}}
```

- Credentials come from the secret store (`password_ref`) or an explicit set value; they are
  visible in `page_transport(action=status)`, never in logs.
- Loopback is always bypassed (handoff console, local fixtures).
- `proxy` applies to the browser context, not to the MCP transport.
- Proxy failure → `PROXY_UNAVAILABLE`; no silent direct fallback unless
  `proxy.fallback_direct=true` (explicit, warned).
- PAC files: not supported by default (avoid remote code); explicit `pac_url` only with
  allowlist.
- Per-profile only; no global proxy mutation.

---

## 2. TLS client certificates

```yaml
tls:
  client_cert: runtime/certs/client.pem   # 0600
  client_key_ref: profile-cert-key        # secret store
  ca_bundle: runtime/certs/ca.pem         # optional
```

- TLS verification is **always on**; no `--ignore-certificate-errors`, no `curl -k`.
- Client cert/key path jailed; key from secret store or `0600` file; never logged.
- Optional client cert for mTLS sites; per profile.
- A mismatched/expired cert → `TLS_CLIENT_CERT_INVALID`; fail closed.

---

## 3. HTTP auth (Basic/NTLM)

- Per-origin credentials in the browser context (`http_credentials`), scoped to the
  origin; never sent cross-origin.
- Credentials from the secret store or an explicit set value; visible in `status`, not
  logged; not exposed to page JS.
- 401 challenge handling is explicit; no global credential cache.
- NTLM/Negotiate supported only where the engine supports it; otherwise
  `HTTP_AUTH_UNSUPPORTED`.
- No credential reuse across profiles.

---

## 4. Politeness and rate limits

Long agents must not cause accidental DoS.

```yaml
politeness:
  per_origin_concurrency: 1       # default
  min_delay_ms: 250
  jitter_ms: 100
  max_retries_429: 3
  respect_retry_after: true
  total_deadline_ms: 30000
  respect_robots: false           # explicit profile policy; default is false
```

- Default: one in-flight navigation per origin per session; actions still can be rapid
  (user-driven), but automated navigation retries are paced.
- On `429`/`503` with `Retry-After`: wait that long (capped), then retry at most
  `max_retries_429` for **idempotent reads/navigations**; never auto-retry a write.
- On repeated 429: `RATE_LIMITED` (retryable true, with `retry_after_ms`).
- Per-origin counters visible in `page_meta(mode=metrics)` and
  `page_transport(action=status)` (bounded labels: origin hash/allowlist id, never full URL).
- `respect_robots` is an **explicit per-profile policy**; the default is `false` because
  the browser acts as an interactive client, not a crawler. The value is reported in
  `page_capabilities`/`page_meta(mode=health)`, so it is never a surprise. If `true`, a disallowed
  navigation returns `ROBOTS_DISALLOWED` (no bypass). Changing it is audited.
- No global parallelism beyond `per_origin_concurrency` for automated navigation.
- User-driven actions via handoff are not throttled.

**Runtime enforcement (M4-FINAL).** The policy above is applied by
`application.transport_guard.TransportGuard`, not only reported by `page_transport`:

| Surface | Behavior |
|---|---|
| `page_nav(goto)` and `act{navigate}` | robots preflight → per-origin slot/pacing → dispatch; `429`/`503` read retry inside the budget |
| `page_nav(back/forward/reload)` | slot/pacing + 429 retry (no target URL for a robots preflight) |
| `page_act`/`page_invoke` navigation write that observed `429`/`503` | one dispatch, then `RATE_LIMITED{method_class:"write", dispatched:true, safe_to_retry_action:false}` |
| proxy error (`ERR_PROXY_*`) | `PROXY_UNAVAILABLE` unless `fallback_direct=true`, which is audited |
| robots denial / 429 exhaustion / proxy failure | one value-free audit row (`origin` label, class, attempt count) |

The guard keeps one bounded map keyed by `(session, origin hash)`. There is no global proxy and
no global limiter: a second session or a second origin has its own slot. `Navigation` carries
the raw `Retry-After` value as a transport observation; it never enters audit or logs.

---

## 5. Network conditions

- `offline` / `slow` / `latency_ms` / `download_kbps` / `upload_kbps` per session/tab for
  deterministic tests (`NETWORK_CONDITIONS`).
- Conditions are opt-in; default natural network.
- Conditions are reset on session close.

---

## 6. Security

- Proxy/cert/auth secrets in the secret store (`STATE.md` §4); `0600`; no logs. Proxy and
  Basic-auth values are visible in `page_transport(action=status)` by ADR 0060; private key
  material remains a reference.
- No proxy PAC remote code; explicit URL only.
- No TLS verification disable.
- Client cert key never exported with a profile unless explicitly included and encrypted.
- Politeness counters use bounded labels (no URL cardinality).

---

## 7. Limits

| Item | Default | Cap |
|---|---|---|
| bypass entries | 20 | 100 |
| proxy retries | 2 | 5 |
| per-origin concurrency | 1 | 4 |
| 429 retries | 3 | 10 |
| Retry-After cap | 60 s | 300 s |
| network condition profiles | 5 | 20 |

---

## 8. Tests

- proxy applied to context, loopback bypassed;
- proxy auth from secret store, not logged;
- proxy failure fails closed; explicit fallback works;
- client cert mTLS handshake; invalid/expired fails;
- Basic auth scoped to origin; cross-origin no header;
- 429 with Retry-After waits and retries idempotent navigation; write not retried;
- per-origin concurrency respected; pacing is per origin, not global;
- robots opt-in denies before dispatch; the change is audited;
- network conditions applied/reset.

Oracles: `tests/unit/test_m4_transport_guard.py` (runtime guard),
`tests/unit/test_m4_transport.py` (configuration and pure policy).

---

## 9. Anti-patterns

- Proxy credentials written to config files/plaintext; a runtime `set_proxy` value is allowed
  and visible in `status` (ADR 0060).
- Disabling TLS verification.
- Global proxy/auth mutations.
- Blind retries on 429 for writes.
- Retrying forever without deadline.
- Using a proxy PAC from an untrusted URL.
- Reporting politeness/robots settings that no dispatch path consults.

---

*End of TRANSPORT.*
