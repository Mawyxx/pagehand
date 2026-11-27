# Reasoning — 2026-11-14 · M4-FINAL-TRANSPORT-ROUTE

## CONTEXT
M4 shipped four network tools and a transport service, but the policy was not on the traffic
path: `TransportService.classify_response` had no caller in navigation or act, robots was only
readable from `page_transport(status)`, and `PROXY_UNAVAILABLE` was only produced by an explicit
`proxy_failure` call. `domain.route_policy.validate_target` rejected a literal private IP but
not a hostname that resolves to one, so `page_route(add, redirect)` could widen egress to
`169.254.169.254`. `page_wait_for(condition=response)` queried from seq 0 and returned the
earliest historical answer. A closed session left its tab/session rules behind, and
`url_regex` was recompiled on every match.

## INTENT
Make the transport policy actually govern navigation and act traffic, close the redirect DNS
SSRF gap at add and apply time, clean route state on session close, compile a route regex once,
and make a response wait mean "the next matching response" with an explicit history cursor.
No new tool, no storage/retention change, no WS/SSE change, no TLS weakening.

## RULE
A02/A10/A14/A18/A42/A44/A46/A50: fail closed, named errors, bounded retries, no silent
fallback, no unbounded maps, deny-by-default egress. A39: one owner per policy — the guard owns
transport decisions, `EgressGuard` owns address denial, `RouteTargetGuard` composes it instead
of copying it. A24/A27/A34: every added behavior has a test whose body asserts the observable
fact. T-876/T-877/T-878/T-889/T-895 are the locked behaviors this change wires to traffic.

## WHY
A rule that only appears in a status payload cannot be tested or trusted. Without a caller,
the 429 budget never protects an origin, robots stays decorative, and a proxy failure silently
goes direct if the engine happens to retry. A literal-only redirect check is exactly the SSRF
gap OWASP A10 names: the attacker controls the hostname and the DNS answer, not the literal.
The wait cursor bug makes a second wait return a stale fact, which is worse than a timeout
because it looks like fresh evidence. Those are correctness and security defects, not polish.

## FIT
The new code sits where the architecture says it should: `application/transport_guard.py` and
`application/route_egress.py` are application owners constructed only in the composition root;
`domain.route`/`domain.route_policy` stay pure; the Playwright bridge receives two callables
(`target_check`, `on_blocked`) so an adapter never imports the application layer. `Network`
records, body storage, retention, streams and TLS are untouched.

## ALT
Option A was to leave policy in `TransportService` and only call `classify_response` from the
tool route, treating navigation as out of scope — rejected because the policy would still not
govern the traffic that causes a 429. Option B was to resolve redirect DNS inside
`domain.route_policy` — rejected because DNS is I/O and the domain layer is pure (A05); it also
would create a second address classifier next to `EgressGuard`. Option C was to forbid every
absolute redirect — rejected because operators need a legitimate cross-origin fixture; an
explicit allowlist preserves control while the default stays deny. Option D was to keep the
wait default at 0 and add a `fresh=true` flag — rejected as a hidden default that preserves the
stale-answer trap for every caller who forgets the flag.

## CHOICE
`TransportGuard` wraps every navigation dispatch (robots preflight, per-origin slot/pacing,
429/503 read classification, proxy mapping) and `ActionService` reports a write 429 without a
second dispatch. `RouteTargetGuard` resolves the redirect target through the shared
`EgressGuard` at add and apply time, and an absolute redirect requires an allowlisted origin
(`PAGEHAND_ROUTE_ALLOWED_ORIGINS`). `RouteStore.release` is called from the session-close hook
and keeps profile rules. `RouteMatch` compiles `url_regex` once. `NetworkWait.wait_response`
defaults the exclusive cursor to `session.network_seq` and documents `since_seq` as the history
escape hatch. ADR 0066b records the decisions and the T-889 test precision change.

## VERIFY
- `tests/unit/test_m4_transport_guard.py` — 429 read retry/exhaustion/cap, write 429 one
  dispatch, robots before dispatch, proxy fail-closed/fallback, proxy-marker precision,
  per-origin pacing/concurrency, `page_act` click 429.
- `tests/unit/test_m4_route_egress.py` — metadata/private DNS at add, rebinding all addresses,
  absolute-origin allowlist, relative path, private opt-in audit, apply-time DNS change,
  cross-origin forged redirect, release + close hook, compile-once.
- `tests/unit/test_m4_runtime_wait.py` — default cursor ignores history, second wait cannot
  replay the first answer.
- `python -m pytest -q`, `python -m ruff check src tests scripts`, `python -m mypy src scripts`,
  and `python scripts/prime_check.py --only rate-limit-gate|retry-policy-gate|ssrf-gate`.
