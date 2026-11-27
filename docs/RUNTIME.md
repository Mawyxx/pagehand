# RUNTIME — browser supervisor, sessions, tabs, leases, recovery

**Status:** design · **Tier:** PRIME+ · **SSOT for:** browser process lifecycle, warm pool,
session/tab registry, leases, ownership, cancellation, recovery, health, engine/device,
multi-client access.

`STABILITY.md` owns navigation/readiness. `STATE.md` owns profiles/cookies/storage.
This file owns **how the browser stays alive and usable continuously**.

---

## 1. Why a runtime, not a call

A request/response browser tool that launches or loses everything between calls is slow
and fragile. Continuous agent work needs:

- a browser process that survives tool calls and MCP restarts;
- sessions and tabs as first-class objects, not implicit context;
- one writer per session, so two agents cannot interleave mutations;
- cancellation and deadlines that leave the browser consistent;
- recovery after crash/restart without silently losing state;
- health and warm capacity, so the first call is not a cold start.

---

## 2. Components

| Component | Responsibility | Owns |
|---|---|---|
| `BrowserSupervisor` | launch/stop browser, engine, warm pool, version pin, memory watchdog, restart backoff | process truth |
| `SessionRegistry` | sessions, tabs, profiles, leases, idle sweep, ownership | live-state truth |
| `Session` | one browser context + tabs + recorders + state | context truth |
| `Tab` | one page + navigation supervisor + snapshot revision | page truth |
| `LeaseManager` | read/write leases, heartbeat, expiry, force | concurrency truth |
| `RecoveryManager` | encrypted session manifest, reopen after restart, interrupted marking | continuity truth |
| `HealthProbe` | CDP ping, process, memory, crash counters, version | health truth |
| `CancellationHub` | cancel tokens, MCP cancellation, abort, cleanup | stop truth |

---

## 3. BrowserSupervisor

- Engines: `chromium` (default), `firefox`, `webkit`; per-session choice, pinned version
  reported in `page_meta(mode=health)`.
- Launch policy:
  - `warm_pool` = 0..4 idle browser processes (default 1) to hide cold start;
  - one process serves many contexts (sessions); a crashed process is replaced with
    exponential backoff (`250 ms → 1 s → 4 s`, capped);
  - browser version is pinned in config; a known-vulnerable build fails closed if
    `browser.pin.enforce=true`.
- Watchdog: RSS/fd/handle thresholds; exceeding `memory_limit_mb` recycles the process
  after draining sessions; session state is saved first.
- Never: `--no-sandbox`, disabled TLS verification, shared process across tenants.
- Observed: process id (metadata only), engine/version, uptime, crash count, memory.

---

## 4. Session model

```json
{
  "session_id": "s_7",
  "profile_id": "p_2",
  "owner_id": "agent-A",
  "engine": "chromium",
  "state": "active|idle|suspended|paused|interrupted|closed",
  "created_at": "…",
  "last_seen_at": "…",
  "tabs": ["t_1", "t_2"],
  "active_tab_id": "t_1",
  "viewport": {"width": 1280, "height": 720},
  "locale": "en-US",
  "timezone": "UTC",
  "device": null,
  "context_mode": "ephemeral|persistent",
  "idle_timeout_s": 1800,
  "max_lifetime_s": 0,
  "idle_action": "suspend",
  "last_checkpoint_at": "…",
  "checkpoint_seq": 12,
  "last_url": "https://…",
  "lease_mode": "write"
}
```

- One live session per profile by default (policy: one profile = one workflow); parallel
  workflows use `page_profile(action=clone)` or explicit attach/force.
- No default hard lifetime. 30 min idle → atomic checkpoint + **suspend** (resumable);
  the next tool call or `page_session(action=resume)` reattaches. Profiles persist until
  explicit `page_profile(action=delete)`; there is no TTL auto-delete.
- Max 3 sessions; max 8 tabs.
- Session close saves `storage_state` and session manifest, then closes context.
- `page_session(action=list)` returns the registry view; profile status is derived from it.

### 4.1 Tabs

```
t_1  page  https://app/…   nav_12  rev_44  active
t_2  page  https://auth/…  nav_03  rev_11
t_3  popup https://…       nav_01  rev_02
```

- `page_tabs(action=list, session_id)` lists tabs, title, URL, active, state.
- `page_tabs(action=open, session_id, url?, activate=true)`.
- `page_tabs(action=switch, session_id, tab_id)`.
- `page_tabs(action=close, session_id, tab_id)`; closing the last tab is refused.
- Popups are tabs with `kind=popup` and an opener id; never silently adopted.
- Each tab has its own `navigation_id`, `dom_revision`, snapshot and recorders.
- Actions target `(session_id, tab_id)`; default is `active_tab_id`.

### 4.2 Multi-origin

- A profile may allow multiple origins (`origins[]`, `cookie_domains[]`) for app + auth +
  CDN flows.
- Cross-origin subresources get no profile auth header (`A02`).
- Public suffixes rejected; cookie domains validated against the profile allowlist.
- A new origin outside the allowlist triggers `ORIGIN_NOT_ALLOWED` unless the profile is
  configured as open.

---

### 4.3 Checkpoints, touch, idle suspension

Long reasoning gaps and multi-hour tasks must not lose the session or the profile.

- `page_session(action=touch, session_id)` resets the idle timer; every tool call also
  touches automatically.
- `idle_timeout_s` (default 1800) is the **idle-suspension** threshold, not a delete timer.
  After an atomic checkpoint the session is suspended (`state=suspended`); the runtime may
  release the browser context, but the session manifest, profile, tabs and last URL remain.
  `0` disables idle suspension.
- `page_session(action=resume)` or the next tool call reattaches; `page_session(action=recover)`
  restores after a crash. The response reports `resumed_from=suspended|crash`.
- `max_lifetime_s` default **0 (unlimited)**: there is no default hard lifetime kill. An
  operator may configure a safety cap; on reaching it the server checkpoints and returns
  `SESSION_EXPIRED{recoverable:true}` with `last_url/tabs`; never a silent kill.
- An active `page_task`/`page_job` keeps the session active and is never suspended or killed
  mid-item; the write lease is pinned for the duration.
- Autosave: `checkpoint_every_actions` (default 10) and `checkpoint_every_s` (default 60)
  write an encrypted checkpoint in the background (non-blocking) containing:
  `storage_state` + optional IndexedDB/cache export + last URL/tabs + `checkpoint_seq`.
- `page_session(action=checkpoint, session_id, include={storage,idb,caches})` forces an atomic
  checkpoint and returns `{checkpoint_seq, bytes, at}`.
- Checkpoints are atomic (temp + fsync + replace); a failed checkpoint keeps the previous
  one and warns; it never corrupts state.
- **Checkpoint barrier:** pause new dispatches, await in-flight action settle, then read
  state; the checkpoint carries `consistent=true|false`. A checkpoint during a half-
  authenticated navigation is never written as `consistent=true`.
- **Lease pinning:** the write lease is renewed for the duration of any in-flight action
  and the entire handoff; `force` waits for/cancels in-flight work, never interleaves.
- On crash/recover, the last checkpoint is the recovery point; `page_session(action=recover)`
  restores tabs/last URL and warns that state may lag by at most one checkpoint interval.
- `page_session(action=pin, session_id, ttl_s?)` disables idle suspension for a bounded
  time (audited); default 24 h, cap 7 days. A pin does not override an operator hard cap.
- A session that is `paused` for handoff is **not** idle-swept while the handoff lease is
  alive.

### 4.4 Persistent context mode

`context_mode`:

| Mode | Storage | Use |
|---|---|---|
| `ephemeral` (default) | `storage_state` encrypted by the server | normal agent sessions |
| `persistent` | Playwright `user_data_dir` per profile | long-lived SPA/IndexedDB/service-worker state |

- `persistent` keeps IndexedDB, CacheStorage and service-worker state natively; it is
  **not** encrypted at rest by the browser. Directory is `0700`, per profile, never
  shared, and removed on profile delete.
- `persistent` profiles must not also be used by `ephemeral` sessions concurrently.
- `page_session(action=reload_state)` explicitly reloads state from disk into a live context; no
  implicit disk→live merge (`STATE.md` §6).
- Portable backup uses `page_profile(action=export)` (`STATE.md` §7); persistent dirs are not copied
  verbatim.
- Security warning is part of `page_profile(action=ensure)` when `persistent` is selected.

---

## 5. Leases and multi-client access

```json
{"session_id":"s_7","owner_id":"agent-A","mode":"read|write","ttl_ms":30000,
 "heartbeat_at":"…","expires_at":"…"}
```

- Multiple `read` leases may coexist.
- One `write` lease; a second writer gets `SESSION_LEASED` with the owner and expiry.
- The default agent owns a `write` lease for its session; `page_act`/`page_invoke` require
  it. Read tools work with `read`.
- `force=true` steals a write lease (audited, explicit).
- Leases expire; a stale lease is reclaimable after `ttl`; heartbeat renews.
- This prevents two agents from interleaving clicks on the same page.

---

## 6. Cancellation and deadlines

- Every MCP call carries a `cancel_token`; MCP cancellation aborts the current operation.
- The runner checks cancellation before dispatch, during waits and between batch actions.
- On cancel:
  - no new action is dispatched;
  - in-flight wait aborts;
  - the browser is left as-is; a fresh snapshot is offered;
  - result is `CANCELLED` (retryable false), trace records the stop point.
- Cancellation never pretends an action did not happen; it reports what was dispatched.
- Deadlines are enforced by `STABILITY.md` §14.

---

## 7. Recovery

### 7.1 Session manifest

Encrypted at `runtime/sessions/<session_id>/manifest.bin`:

```json
{"profile_id":"p_2","engine":"chromium","tabs":[{"url":"…","title":"…"}],
 "active_tab":0,"viewport":{},"locale":"…","timezone":"…","device":null,
 "context_mode":"ephemeral|persistent","checkpoint_seq":12,"last_url":"https://…",
 "checkpoint_at":"…"}
```

- Encrypted with the profile key (AES-256-GCM, AAD=session id); no plaintext URLs in DB.
- Written on tab open/close and session close, not on every action.
- Deleted when the session closes cleanly and `save=false` or on profile delete.

### 7.2 Restart behaviour

- On MCP start: any manifest not owned by a live process is marked `suspended` if it has a
  consistent checkpoint, otherwise `interrupted`.
- `page_session(action=resume, session_id)` reopens a `suspended` session from its checkpoint.
- `page_session(action=recover, session_id)`:
  1. verifies the profile and manifest;
  2. opens a new context with decrypted `storage_state`;
  3. reopens tabs at recorded URLs (best effort);
  4. returns `recovered=true` and `warnings[]`.
- No guarantee of form state, scroll, JS heap or in-flight requests (`AC-046`).
- A profile deleted while interrupted cannot be recovered (`PROFILE_NOT_FOUND`).

### 7.3 Crash classes

| Crash | Behaviour |
|---|---|
| page/tab crash | tab `crashed`, session survives; `page_tabs(action=recover)` reopens URL |
| context crash | session `interrupted`; recover or close |
| browser process crash | all sessions `interrupted`; supervisor relaunches; `page_meta(mode=health)` reports |
| CDP disconnect | mark degraded, retry connect; if failed → interrupted |
| OOM / watchdog | drain + save + recycle; sessions recovered on demand |

---

## 8. Health

`page_meta(mode=health)` returns:

```json
{
  "browser": {"engine":"chromium","version":"…","pid":1234,"uptime_ms":…,
              "memory_mb":420,"crashes":0,"warm_pool":1},
  "sessions": [{"session_id":"s_7","state":"active","tabs":2,"owner":"agent-A"}],
  "limits": {"sessions":3,"tabs_per_session":8,"memory_limit_mb":2048},
  "degraded": false
}
```

Errors: `BROWSER_UNAVAILABLE`, `BROWSER_CRASHED`, `BROWSER_DEGRADED`,
`CDP_DISCONNECTED`, `SESSION_LEASED`, `LEASE_EXPIRED`, `RECOVERY_FAILED`.

---

## 9. Limits

| Item | Default | Cap |
|---|---|---|
| browser processes (warm pool) | 1 | 4 |
| sessions | 3 | 10 |
| tabs per session | 8 | 32 |
| session idle before suspend | 30 min | config (0 = off) |
| session hard lifetime | off | config (operator only) |
| checkpoint every | 10 actions / 60 s | config |
| session pin | off | 7 days |
| persistent profiles | 10 | 50 |
| write lease TTL | 30 s | 5 min |
| read lease TTL | 60 s | 5 min |
| memory limit | 2048 MB | 8192 MB |
| restart backoff | 250 ms → 4 s | 30 s |
| cancel grace | 2 s | 10 s |

---

## 10. Tests

- warm pool hides cold start;
- browser crash → all sessions interrupted → recover;
- tab crash → tab recover, session survives;
- write lease conflict → `SESSION_LEASED`, force works;
- read leases coexist;
- cancellation stops batch and reports dispatched actions;
- recovery restores tabs and cookies, not form state;
- checkpoint restores last URL/tabs and warns about lag;
- idle suspension checkpoints and resumes; the profile and tabs survive;
- active `page_task`/`page_job` is never suspended or killed mid-item;
- no default hard lifetime kill; an operator-configured cap is recoverable;
- pin prevents idle suspension; pin is audited;
- profiles are never auto-deleted; explicit delete is the only default path;
- autosave does not block an action;
- persistent context keeps IndexedDB across close/reopen; directory `0700`;
- persistent vs ephemeral profile conflict is refused;
- multi-origin profile allows configured origins, rejects others;
- engine/device/locale applied to context;
- memory watchdog recycles after save;
- no zombie processes after close.

---

## 11. Anti-patterns

- Launching a browser per tool call.
- One global session map with no ownership/leases.
- Reusing a context across profiles or agents without a lease.
- Silent session loss on MCP restart.
- Recovery that pretends form state survived.
- `force` used implicitly.
- Tabs adopted silently from popups.
- Saving state only on close for long sessions.
- Killing a session on a hard lifetime timer while work is active.
- Auto-deleting profiles by TTL or “unused” heuristics.
- Sharing a persistent `user_data_dir`.
- Treating a checkpoint as form-state durability.

---

*End of RUNTIME.*
