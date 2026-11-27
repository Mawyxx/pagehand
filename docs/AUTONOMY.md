# AUTONOMY — autonomous-first browser for the agent

**Status:** design · **Tier:** PRIME+ · **SSOT for:** autonomy policy, human dependency,
bootstrap without a person, secret sources, optional handoff.

The product is **the agent’s own browser**, not a shared human+agent cockpit. The agent
starts, authenticates, works and finishes by itself. A human is an **optional fallback**,
never a required setup step.

---

## 1. Modes

| Mode | Human at start | Human handoff | Secret prompt | Use |
|---|---|---|---|---|
| `full` (default) | no | disabled | no | autonomous agent |
| `assisted` | no | enabled on request | enabled | CAPTCHA/MFA fallback |
| `supervised` (optional) | no | enabled | enabled | high-stakes, human on standby |

- `full` is the default: no token entry, no approval prompts, no “ask the user”.
- `assisted` is opt-in per profile/run; the agent still works alone, but may call
  `page_handoff` when it explicitly needs a human.
- `supervised` only adds optional review; it is not required for normal work.

---

## 2. No human bootstrap

- The agent creates profiles itself: `page_profile(action=ensure)`.
- Secrets come from **env / encrypted file / OS keyring / KMS**, never from a required
  human prompt at start.
- The agent can log in through the normal page (forms, cookies, storage, SSO); it does not
  need a human to paste tokens.
- `page_secret(action=create, source=env|file)` is available in `full`; `source=prompt`
  is only in `assisted`.
- No “first-run wizard”, no mandatory browser window, no human click to start.

---

## 3. Profiles that live long

- Persistent profile per site/account: cookies, localStorage, IndexedDB (persistent
  context), service-worker caches.
- Encrypted `storage_state`, checkpoints every N actions/seconds, `checkpoint_seq`,
  recovery, archive, manual purge.
- Profile clone for parallel workflows; no human needed.
- PageHand imposes **no default hard session lifetime**. Idle suspends the session after
  an atomic checkpoint; the next call resumes it. Active tasks are never suspended mid-item.
- Profiles are never auto-deleted; only explicit `page_profile(action=delete)` (or an
  operator-enabled purge policy, default off) removes them.
- Remote site sessions may expire (the site decides); the profile survives, and the agent
  re-authenticates or reports `AUTH_REQUIRED`.
- “Infinite” is not literal cookies: the profile is durable, the remote session may not be.

---

## 4. Auth without a human

- The agent uses the page: login form, SSO redirect, cookies, storage, `secret_ref`
  (origin-bound) from env/keyring, or an ephemeral `secret_handle` for one-shot values.
- TOTP may be filled from `totp_secret_ref` **only if the profile explicitly allows it**.
- CAPTCHA/MFA that the agent cannot pass:
  - `full`: returns `AUTH_REQUIRED`/`CAPTCHA_SUSPECTED`; the agent can choose another path,
    retry later, or switch to `assisted`.
  - `assisted`: `page_handoff` opens the native console + live browser; human helps; agent
    resumes with a fresh page.
- No credential storage, no CAPTCHA solving, no MFA bypass.

---

## 5. Optional handoff, not a dependency

- `page_handoff` is a **fallback**. It is not called by normal flows and not required to
  start or use the browser.
- `full` mode disables it (`HANDOFF_DISABLED`); `assisted` enables it.
- The console is not part of the server bootstrap; no display is required for autonomous
  work.
- A session can be paused only by an explicit handoff request, never by “waiting for a
  human” implicitly.

---

## 6. What the agent sees

- Full page text (`page_read(mode=text)`), structured model (`page_read(mode=observe|snapshot)`), forms, tables,
  element ids, console/errors, network, screenshot, source.
- CAPTCHA/MFA pages are visible as text and/or screenshot (`img alt`, labels, challenge
  text); the agent gets `AUTH_REQUIRED`/`CAPTCHA_SUSPECTED` hints.
- No hidden human-only state: if the page is blocked, the error says why.

---

## 7. Invariants

| ID | Invariant |
|---|---|
| A1 | Starting a session never requires a human. |
| A2 | No mandatory token/password prompt at bootstrap. |
| A3 | `full` mode never blocks on a human. |
| A4 | Handoff is explicit (`assisted`) and terminal (return/timeout/abort). |
| A5 | Secrets come from env/keyring/file; no plaintext in chat. |
| A6 | Profiles persist; remote session expiry is reported, not hidden. |
| A7 | The agent can do short and long tasks without a human. |
| A8 | Profiles are never auto-deleted; only explicit delete or an operator-enabled purge removes them. |
| A9 | A session has no default hard lifetime; idle suspends after a checkpoint, and active tasks are never suspended mid-item. |

---

## 8. Config

```yaml
autonomy:
  mode: full                 # full | assisted | supervised
  allow_handoff: false       # true only in assisted/supervised
  allow_secret_prompt: false # true only in assisted/supervised
  bootstrap: agent           # agent | operator (never "human required")
```

Per-profile override is allowed; `full` is the default for new profiles.

---

## 9. Tests

- create profile + open session with no human, no prompt;
- login via form + secret from env/keyring;
- persistent profile restores cookies/IDB after 24 h;
- `full` + CAPTCHA → `AUTH_REQUIRED`, no hang, no hidden human;
- `assisted` + CAPTCHA → handoff request, human help, resume;
- no mandatory token entry at startup;
- no approval prompt in `full`;
- profile clone and task run with no human.

---

## 10. Anti-patterns

- “Ask the user for a token” as the first step.
- A mandatory browser window before the agent can work.
- Handoff always on, or a human in every flow.
- Treating CAPTCHA as a normal step rather than an exception.
- Storing secrets in chat/config.
- Hiding a blocked page instead of `AUTH_REQUIRED`.
- Killing a session on a hard lifetime timer while work is active.
- Auto-deleting profiles by TTL or “unused” heuristics.

---

*End of AUTONOMY.*
