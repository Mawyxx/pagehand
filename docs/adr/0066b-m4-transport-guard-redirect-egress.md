# ADR 0066b — M4 transport policy reaches traffic; redirects resolve before egress

## CONTEXT
Three M4 surfaces were readable but not effective:

1. `TransportService` could classify a `429`/`503`, but nothing called it from a navigation or
   an action. Robots and proxy failure were likewise only visible through
   `page_transport(status)`. The transport policy was decoration (A36).
2. `domain.route_policy.validate_target` is pure and rejects only a literal IP. A redirect rule
   such as `to=http://evil.test/` passes validation, and the browser receives a `Location`
   header whose hostname may resolve to `169.254.169.254` or a private address. That is an
   SSRF primitive on the interception path (A18, T-895).
3. `page_wait_for(condition=response)` queried the journal from seq `0` and returned the first
   historical response, so a repeated wait answered with the same old fact. That contradicts
   the meaning of "wait" and T-889's one-recorder claim.

A stored redirect rule also outlived the session that created it, and `url_regex` was compiled
on every request match.

## OPTIONS
1. **Leave transport policy on the `page_transport` read surface.** Rejected: a rule that no
   traffic path consults is not a control; the 429/robots/proxy promises in TRANSPORT §4 would
   remain unproven.
2. **Reject only literal IPs in `domain.route_policy`.** Rejected: a hostname is the normal
   SSRF vector; DNS resolution is I/O and cannot live in the domain layer (A05).
3. **Runtime `TransportGuard` in application; redirect target guard resolves through the one
   `EgressGuard`; wait cursor defaults to the session epoch.** Chosen. The domain stays pure,
   the egress policy has one owner, and every decision is audited with bounded labels.
4. **Make absolute redirects always illegal.** Rejected as the only control: operators do have
   legitimate cross-origin fixtures, so an explicit origin allowlist is the escape hatch; the
   default is deny.

## CHOICE
- **Transport runtime.** `application.transport_guard.TransportGuard` owns robots, per-origin
  pacing/concurrency, `429`/`503` classification and proxy failure. `NavigationSupervisor`
  routes every navigation through it; `ActionService` reports a write `429` without a second
  dispatch. A read navigation retries at most `max_retries_429` (default 3) inside
  `total_deadline_ms`; the delay is `Retry-After` capped by `retry_after_cap_ms`. A write is
  never retried. A proxy error fails closed with `PROXY_UNAVAILABLE` unless
  `proxy.fallback_direct=true`, which is audited. Nothing is global: state is keyed by
  `(session, origin hash)` and bounded by `counters_cap`.
- **Redirect DNS.** `application.route_egress.RouteTargetGuard` resolves an absolute redirect
  target through the same `EgressGuard` used for navigation (`address_denied`, all addresses),
  at `page_route(add)` and again in the interception callback. A cross-origin absolute target
  must be in the operator allowlist (`PAGEHAND_ROUTE_ALLOWED_ORIGINS`); a relative target is
  same-origin and needs no DNS proof. Without a resolver, an explicit allowlist is the
  compensating control. A denial is `POLICY_BLOCKED` (address class) or `ORIGIN_NOT_ALLOWED`
  (origin), always before a `Location` header is produced.
- **Session release.** `RouteStore.release(session_id)` drops tab/session rules and keeps
  profile rules; `RouteService.release_session` is registered on the session-close hook and
  audited once (idempotent).
- **Regex lifetime.** `RouteMatch` compiles `url_regex` once in `__post_init__`; `matches`
  reuses the compiled pattern.
- **Wait cursor.** `NetworkWait.wait_response` defaults the exclusive cursor to the session
  `network_seq` at call entry. The locked T-889 tests that expect a historical answer now pass
  `since_seq=0` explicitly; their oracle is unchanged. This is an added precision, not a
  weakened assertion; the two affected tests keep the same observable claim and gain the
  explicit cursor. A new test proves a second wait cannot replay the first answer.

## REASON
A policy that is not on the dispatch path cannot be tested, audited or trusted. One guard for
navigation and act keeps the rule in one place (A39); reusing `EgressGuard` avoids a second DNS
classifier that would drift (A39/A44). Resolving at add time prevents storing an unsafe rule;
resolving again at apply time closes rebinding. Default-deny origins mean a tool argument can
never widen egress, while the explicit allowlist keeps the operator in control (A02/A18/A46).
One compiled regex per rule removes a per-request cost that grows with traffic (A48) without
changing match semantics. A wait that returns history is not a wait; the cursor makes the fact
honest and keeps the one-recorder claim (T-889).

## TRADE-OFF
- A read navigation can now take up to the 429 deadline plus delays; the dispatch count is
  bounded and visible in audit.
- A 429 that arrives on a write is reported as `RATE_LIMITED{method_class: write}` after the
  side effect; it is not retried, so the agent must decide whether the write landed.
- Absolute cross-origin redirects are refused by default. Operators who need them must set
  `PAGEHAND_ROUTE_ALLOWED_ORIGINS`, which is a config change, not a tool argument.
- Apply-time DNS adds one resolution per redirect (cached by the OS resolver). A DNS outage
  fails closed (`dns_timeout`/`dns_unresolved`), which can break a redirect rule whose host was
  fine at add time.
- `page_wait_for(condition=response)` no longer answers with history by default; callers that
  intentionally read an older answer pass `since_seq` (documented, no new tool).
- The wait default change touched two T-889 unit tests to add an explicit cursor. The lock's
  observable assertions were preserved; this ADR records the precision change.

## REVISIT-IF
- Per-origin concurrency must be shared across sessions or processes (then it belongs to a
  shared limiter owner, not this in-process map).
- Redirects need a per-rule allowlist instead of the profile-wide origin list.
- The deployment needs a configurable "wait includes in-flight responses that started before
  the call" mode; that is a new explicit flag and a new contract decision.
