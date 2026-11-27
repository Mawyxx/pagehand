# HANDOFF — native human-in-the-loop

**Status:** implemented (M3-S4 protocol; native console M7) · **Tier:** PRIME+ · **SSOT for:** human handoff lifecycle, native
console UI, tokens, pause/resume, timeout/abort, remote display, audit.

**Optional fallback:** the default product is autonomous (`AUTONOMY.md` `full` mode). This
document defines the `assisted`/`supervised` capability when a human is explicitly allowed
to help. It is not required to start, log in, or use the browser.

The agent can say: **"I need a human here"** — open the live browser on the person's PC,
show a native always-on-top panel with instructions and one big **Return control** button,
pause the agent, and continue with a fresh snapshot when the human is done. CAPTCHA, MFA,
SSO consent, payment confirmation and manual navigation are optional handoff states, not
dead ends and not normal flow.

---

## 1. Goals

| ID | Goal |
|---|---|
| H1 | One **blocking** tool call asks for help. The agent is frozen and receives **no response** until the human returns control, aborts, or the server timeout fires. |
| H2 | Human sees the real page and interacts directly; the server never handles credentials. |
| H3 | The return button is native/companion UI, not injected into the page — a page cannot spoof it. |
| H4 | Return gives the agent a fresh `PageModel`, diff, console/errors and a human note. |
| H5 | Timeout/abort leaves the session paused and recoverable, never half-resumed. |
| H6 | Local by default (loopback); remote display only with explicit transport + token. |
| H7 | No credentials, keystrokes or page values are stored or logged. |
| H8 | No polling loop and no early “pending” response. The only agent-facing result is terminal. |

---

## 2. Modes

| Mode | When | What opens |
|---|---|---|
| `local_headed` (default) | server and human on the same PC | headed Chromium + native console |
| `local_attach` | browser already visible | console attaches to the live window |
| `remote_display` | headless server/VPS | VNC/remote desktop + console overlay |
| `url_fallback` | no native app / CI | one-time loopback URL opened on the human's machine |
| `native_overlay` | desktop | always-on-top console bar + browser window |

The native console is **PageHand Console** (Tauri 2 recommended; Electron or pywebview
acceptable). It is a separate process, not a browser extension and not page-injected DOM.

**MVP path:** M3 ships the blocking protocol + `url_fallback` (loopback web console), so
auth/MFA work is usable before the native app exists. M7 ships the signed Tauri console
(tray, always-on-top, deep links). The `url_fallback` remains for CI/headless.

---

## 3. Components

```
┌──────────────────────────────┐
│ MCP client (agent)           │
│ page_handoff(action=request, ...)    │
└──────────────┬───────────────┘
               │
┌──────────────▼───────────────┐        loopback WS/HTTP (one-time token)
│ HandoffCoordinator (server)  │◀────────────────────────────────────────┐
│ state machine · tokens       │                                         │
│ pause/resume · audit         │        ┌──────────────────────────────┐ │
└──────────────┬───────────────┘        │ PageHand Console (native)    │ │
               │ Playwright             │ panel · checklist · button   │ │
┌──────────────▼───────────────┐        │ always-on-top · tray · deep  │ │
│ headed browser (live session)│        │ link · VNC/fallback URL      │ │
│ human interacts directly     │        └──────────────────────────────┘ │
└──────────────────────────────┘                                         │
               └───────────── return token + note ──────────────────────┘
```

- `HandoffCoordinator`: state machine, single-use tokens, timeout, pause/resume, audit,
  and the **blocked MCP request** that is resolved exactly once at a terminal state.
- `PageHand Console`: native window; shows reason/instructions/checklist/countdown;
  big **Return control** button; "Open browser", "Abort", "Copy details"; always-on-top
  mini-bar while human works.
- `Browser`: the real headed session; human clicks/types directly; no proxy UI injected
  into the page.
- `EventBus`: emits `handoff_requested/started/returned/timeout/aborted`.

---

## 4. State machine

```
idle
  └─ request (blocking call opens) ─▶ waiting_human
                   ├─ human_return ─▶ returned ─▶ resumed ─▶ terminal response
                   ├─ timeout ──────▶ timed_out (paused) ─▶ terminal response
                   ├─ human_abort ──▶ aborted (paused) ─▶ terminal response
                   ├─ agent_cancel ─▶ cancelled (paused) ─▶ terminal response
                   ├─ client_disconnect ─▶ detached (handoff continues)
                   │                         ├─ human_return ─▶ returned_detached
                   │                         ├─ timeout ─────▶ timed_out_detached
                   │                         └─ attach ──────▶ waiting_human
                   └─ crash ────────▶ interrupted (recover)
```

- **One pause owner:** `HandoffCoordinator` owns `SESSION_PAUSED` for every reason
  (`auth|mfa|captcha|reauth|payment|legal|manual`). `STATE.md` §5 auth handoff is a reason,
  not a second state machine.
- While `waiting_human`, **all** session tools except handoff `attach/status/cancel/events`
  return `SESSION_PAUSED`; the agent has no page to act on. Reads are not a progress
  channel — the agent is blocked in the call.
- **Dual contract:** `wait=true` (default) is the blocking call and resolves **exactly
  once** at a terminal state. `wait=false` (for clients with short call timeouts) returns
  `{handoff_id, console_url, state:"waiting_human"}` immediately; the agent then calls
  `page_handoff(action=attach, handoff_id)` which **blocks** until terminal. There is no
  polling loop; `page_handoff(action=status)` is diagnostics only.
- The write lease is **pinned/renewed** for the entire handoff; no second agent can
  mutate the page. `force` waits for/cancels in-flight work.
- **Terminal recovery:** after `completed|timeout|aborted|cancelled|failed`, the session is
  paused but not wedged. `page_session(action=resume)` (agent-visible) resumes it,
  `page_session(action=close)` is allowed, and a new handoff is allowed (no stale
  `HANDOFF_BUSY`). `HANDOFF_RESULT_EXPIRED` still leaves the session recoverable.
- On return, the lease is still valid; the terminal response carries the fresh snapshot,
  diff and human note.
- If the MCP client disconnects or enforces its own timeout, the handoff continues in
  `detached`; `page_handoff(action=attach, handoff_id)` re-enters the blocking wait and returns the
  stored terminal result (within `result_ttl_ms`). See §5.1.

---

## 5. Request (blocking by default)

```json
{
  "session_id": "s_7",
  "tab_id": "t_1",
  "reason": "captcha|mfa|oauth_consent|reauth|payment|legal|manual|other",
  "instructions": "Solve the CAPTCHA in the browser, then press Return control.",
  "checklist": ["Complete the CAPTCHA", "Do not close the tab"],
  "timeout_ms": 600000,
  "result_ttl_ms": 600000,
  "transport": "local_headed|remote_display|url_fallback|native_overlay",
  "allow": {"navigate": true, "act": true, "upload": false},
  "screenshot": true,
  "wait": true
}
```

- `instructions` is agent-authored text, bounded (≤2000 chars), displayed as data.
- `checklist` is optional; the console shows checkboxes (human-confirmed, not enforced
  unless `require_checklist=true`).
- `allow` is advisory logging of what the human may do; the human always has browser
  control. `upload` defaults false.
- **`wait=true` (default): the call blocks.** It does not return a `waiting_human` or
  `pending` payload. It holds the MCP request open until a terminal state:
  `completed`, `timeout`, `aborted`, `cancelled`, `failed`.
- **`wait=false`:** returns `handoff_id` + `console_url` immediately; then
  `page_handoff(action=attach, handoff_id)` blocks until terminal. This is for MCP clients
  with a short call timeout, not a polling mode.
- `timeout_ms` default 10 min, cap 30 min; server clock is authoritative. Client
  disconnects/timeouts do not end the handoff (§5.1).
- `result_ttl_ms` keeps a terminal result available for `page_handoff(action=attach)` if the agent
  was detached (default 10 min, cap 30 min).

Terminal response (returned exactly once):

```json
{
  "status": "completed",
  "handoff_id": "h_3",
  "session_id": "s_7",
  "tab_id": "t_1",
  "reason": "captcha",
  "duration_ms": 42000,
  "checkpoint": {"checkpoint_seq": 13, "consistent": true},
  "human_note": "CAPTCHA solved",
  "checklist": [{"item": "Complete the CAPTCHA", "checked": true}],
  "navigation": {"navigation_id": "nav_12", "from": "…", "to": "…", "status": 200},
  "snapshot": { "snapshot_id": "snap_…", "url": "…", "ready_state": "complete" },
  "diff": { "changed": [] },
  "console": {"errors": 0, "warnings": 1},
  "page_errors": []
}
```

Non-completed terminal states use `ok:false` and still include `snapshot`/`navigation`:

```json
{"ok": false, "error": {"code": "HANDOFF_TIMEOUT", "retryable": true,
 "details": {"handoff_id": "h_3", "duration_ms": 600000, "state": "paused"}},
 "data": {"snapshot": {…}, "navigation": {…}}}
```

- `handoff_token` is 256-bit, single-use, session-bound, TTL-bound; the URL uses a
  fragment (`#token`) so the token is not sent in HTTP logs.
- The console connects over loopback with the token; remote requires TLS + explicit
  transport + token.
- `resume_token` is separate and only accepted by the server from the console.

### 5.1 Client disconnect / detached

MCP clients may enforce a shorter call timeout. The handoff is **not** cancelled by a
client disconnect.

- Server state becomes `detached`; the console stays active; the timer continues.
- If the human returns before the timer: terminal result is stored under `handoff_id` for
  `result_ttl_ms`; `page_handoff(action=attach, handoff_id)` re-enters the blocking wait and
  returns it immediately (or waits if still pending).
- If the timer fires while detached: `timed_out_detached`; attach returns
  `HANDOFF_TIMEOUT` with the snapshot.
- If no attach within `result_ttl_ms` after a terminal state: `HANDOFF_RESULT_EXPIRED`;
  session stays paused; the agent must call `page_handoff(action=status)` (diagnostics only) or
  start a new handoff.
- `page_handoff(action=attach)` is the **only** recovery path; `page_handoff(action=status)` is not a
  polling substitute and returns metadata only.

### 5.2 Duplicate requests

- While one handoff is active for a session, a second `page_handoff(action=request)` returns
  `HANDOFF_BUSY` with `{handoff_id, state, attachable:true}`.
- `page_handoff(action=request, attach=true)` attaches to the existing handoff instead of creating a
  second console.
- `page_handoff(action=cancel, handoff_id)` is the only way to end an active handoff from the
  agent; it returns `HANDOFF_CANCELLED` and leaves the session paused.

### 5.3 Timeout vs return precedence

- The server state machine applies **one** transition. If the timer fires before the
  human's return is accepted, the result is `HANDOFF_TIMEOUT`; a late return is rejected
  with `HANDOFF_TIMEOUT` and the console closes.
- If the return is accepted first, the timer is cancelled and the result is `completed`.
- No state can transition twice; the blocked MCP call resolves exactly once.

### 5.4 Progress while blocked

- The server emits MCP `notifications/progress` heartbeat every 15 s with `elapsed_ms` and
  `remaining_ms`. This is liveness, not a result.
- No `notifications` message carries the final snapshot; only the terminal call does.

---

## 6. Native console UI

### 6.1 Main panel

```
┌──────────────────────────────────────────────────────────────┐
│  PageHand — Нужна ваша помощь                    h_3 · 09:41 │
├──────────────────────────────────────────────────────────────┤
│  Причина: CAPTCHA                                            │
│                                                              │
│  Агент просит:                                               │
│  «Решите CAPTCHA в открытом браузере, затем нажмите          │
│   Вернуть управление.»                                       │
│                                                              │
│  Чек-лист:                                                   │
│   [ ] Complete the CAPTCHA                                   │
│   [ ] Do not close the tab                                   │
│                                                              │
│  Страница: https://app.example.com/challenge                 │
│  Таймаут: 09:59                                              │
│                                                              │
│  [ Открыть браузер ]   [ Прервать ]                          │
│                                                              │
│  ┌────────────────────────────────────────────────────────┐  │
│  │            ВЕРНУТЬ УПРАВЛЕНИЕ АГЕНТУ                    │  │
│  └────────────────────────────────────────────────────────┘  │
│  Ctrl+Shift+Enter                                            │
└──────────────────────────────────────────────────────────────┘
```

- Big primary button, high contrast, keyboard shortcut `Ctrl+Shift+Enter`.
- Always-on-top mini-bar while the human works: "Агент на паузе — Вернуть управление".
- "Открыть браузер" focuses the live window; "Прервать" aborts.
- Optional human note field before return ("что сделал").
- Accessibility: focus trap, screen-reader labels, high contrast, no color-only cues.
- The console never renders page HTML; it renders agent instructions and metadata only.

### 6.2 Return

1. Human presses **Return control** (or shortcut).
2. Console sends `resume_token` + optional note + checklist state.
3. Server verifies token/session/state; **forces an atomic checkpoint** (auth cookies
   survive an immediate crash), captures snapshot, diff, console/errors, URL; redacts
   `code/state/SAMLResponse/access_token` from URL fields.
4. The **blocked `page_handoff(action=request)` call resolves now** with `status=completed` and the
   snapshot/note. If the agent was detached, the result is stored under `handoff_id`.
5. Session `resumed`; audit row: handoff id, reason, duration, transport, note length
   (never note content by default), result.

### 6.3 Timeout / abort

- Timeout: console shows countdown; on expiry the blocked call resolves with
  `HANDOFF_TIMEOUT` and a snapshot; session remains `paused` and recoverable. No automatic
  resume.
- Human abort: `HANDOFF_ABORTED`; the blocked call resolves; session remains paused.
- Agent cancel: `HANDOFF_CANCELLED`; console closes; the blocked call resolves; session
  paused.
- Browser closed/crash: `HANDOFF_FAILED`/`interrupted`; the blocked call resolves if the
  server is alive, otherwise recovery applies.
- A late return after timeout is rejected; the blocked call already resolved.

### 6.4 Native shell architecture

- **Stack:** Tauri 2 (Rust core + system WebView) recommended; Electron or pywebview are
  acceptable fallbacks. Small binary, native window, tray, always-on-top, deep links.
- **Transport:** loopback WebSocket/HTTP to the server; one-time token in a header or URL
  fragment; TLS not required on loopback, required for remote display.
- **No remote code:** the UI loads local assets only; CSP `default-src 'self'`; no
  `eval`; no page HTML.
- **Window model:**
  - main "Action required" panel (instructions/checklist/countdown/button);
  - always-on-top mini-bar while the human works;
  - browser window managed by the server (headed Chromium), focused on request.
- **OS integration:** system tray, notifications, single-instance lock, deep link
  `pagehand://handoff/...`, keyboard shortcut, accessibility labels.
- **Packaging:** signed per-OS bundles (`pagehand-console`), no auto-update from untrusted
  channels; update manifest signed.
- **Failure:** if the console cannot start → `HANDOFF_UNAVAILABLE`; `url_fallback` opens a
  one-time loopback page instead.
- **Isolation:** the console has no filesystem/network rights beyond loopback and the
  handoff token; it never reads cookies or page storage.

---

## 7. Trigger policy

- The agent may request handoff at any time.
- **The agent does not poll.** It calls `page_handoff(action=request)` once and waits for the
  terminal result. `page_handoff(action=status)` exists only for detached recovery/diagnostics.
- Auth wall detection (`401/403`, login URL, CAPTCHA markers) produces an
  `AUTH_REQUIRED`/`CAPTCHA_SUSPECTED` hint; it **never auto-pauses** unless
  `auto_handoff.enabled=true` (config, default false).
- MFA/TOTP: optional `totp_secret_ref` may fill a TOTP field if the program explicitly
  allows it; otherwise handoff.
- No CAPTCHA solving, no MFA bypass, no credential storage.

---

## 8. Security

- Loopback bind `127.0.0.1` by default; random port; `Host`/`Origin` checks; no CORS `*`.
- One-time tokens: 256-bit, TTL, session-bound, single-use; fragment/deep-link or
  authenticated WS; never logged.
- Native console is separate from the page; page JS/DOM cannot render or spoof the return
  button (no extension overlay, no injected DOM).
- Human types credentials directly into the browser; the server does not read them and
  does not log keystrokes.
- No screen recording/keylogging by default; optional screenshot on request/return is
  `0600` and sensitive.
- Remote display requires explicit `transport=remote_display`, TLS, token, and user
  consent; no public exposure by default.
- Page content is untrusted and may socially engineer the human; the console shows the
  agent's instructions, not page text, and warns that the page is untrusted.

---

## 9. Tools

| Tool | Purpose |
|---|---|
| `page_handoff(action=request)` | **blocking**: freezes the session and returns only at terminal state (or attaches with `attach=true`) |
| `page_handoff(action=attach)` | re-enter the blocking wait after client disconnect; returns stored terminal result |
| `page_handoff(action=status)` | diagnostics/detached only; never a polling substitute |
| `page_handoff(action=cancel)` | agent cancels; blocked call resolves `HANDOFF_CANCELLED`; session paused |
| `handoff_resume` | console-only return (token); not exposed to the agent |
| `page_handoff(action=events)` | events for the handoff |

Errors: `HANDOFF_REQUIRED`, `HANDOFF_BUSY`, `HANDOFF_TIMEOUT`, `HANDOFF_ABORTED`,
`HANDOFF_CANCELLED`, `HANDOFF_UNAVAILABLE`, `HANDOFF_DENIED`, `HANDOFF_TOKEN_INVALID`,
`HANDOFF_FAILED`, `HANDOFF_RESULT_EXPIRED`, `AUTH_STALE`, `AUTH_CONFLICT`,
`AUTH_BLOCKED_BY_BOT_DEFENSE`, `HANDOFF_UNSUPPORTED_AUTHENTICATOR`, `SESSION_PAUSED`.

---

## 10. Events

```json
{"kind":"handoff_requested","handoff_id":"h_3","reason":"captcha","transport":"local_headed"}
{"kind":"handoff_started","handoff_id":"h_3","console":"native"}
{"kind":"handoff_returned","handoff_id":"h_3","duration_ms":42000,"note":"done"}
{"kind":"handoff_timeout","handoff_id":"h_3"}
{"kind":"handoff_aborted","handoff_id":"h_3","by":"human|agent|timeout"}
{"kind":"handoff_detached","handoff_id":"h_3"}
{"kind":"handoff_attached","handoff_id":"h_3","result":"completed|timeout"}
{"kind":"handoff_result_expired","handoff_id":"h_3"}
```

No credentials or page values.

---

## 11. Tests

- `page_handoff(action=request)` blocks; it returns **only** on completed/timeout/abort/cancel/
  failed — no `waiting_human` payload;
- while frozen, all session tools except `page_handoff(action=attach|status)` return
  `SESSION_PAUSED`;
- return resolves the blocked call exactly once with snapshot + diff + note;
- timeout resolves with `HANDOFF_TIMEOUT` + snapshot and leaves the session paused;
- a return that arrives after timeout is rejected; no double resolution;
- client disconnect → `detached`, console continues; `page_handoff(action=attach)` returns the
  terminal result within `result_ttl_ms`;
- no attach within TTL → `HANDOFF_RESULT_EXPIRED`, session still paused;
- token single-use, wrong token `HANDOFF_TOKEN_INVALID`;
- human abort and agent cancel resolve the blocked call;
- page cannot spoof the native button (no DOM overlay);
- no credential/keylogging in logs/audit;
- local-only bind; remote requires explicit transport + TLS;
- headed launch and url_fallback;
- handoff during navigation settles before pause;
- handoff after auth wall returns to authenticated page;
- concurrent second handoff → `HANDOFF_BUSY`; `attach=true` joins it.

---

## 12. Anti-patterns

- Asking a human to paste a password into chat/MCP.
- Injecting the return button into page DOM or a browser extension.
- Auto-resuming without a token/snapshot.
- Logging human keystrokes or page values.
- Publicly exposing the handoff URL.
- Treating timeout as success.
- Solving CAPTCHA/MFA programmatically.
- Returning a `pending`/`waiting_human` response and polling.
- Letting a client timeout silently cancel the handoff.

---

*End of HANDOFF.*
