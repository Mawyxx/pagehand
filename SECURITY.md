# Security policy

## Supported versions

Security fixes target the current `0.1.x` line. Older snapshots are not maintained.

## Reporting a vulnerability

Use the repository's Security tab and choose "Report a vulnerability" to open a private GitHub Security Advisory. Do not open a public issue for a suspected vulnerability.

Include the affected version or commit, the tool and action, the exact request, the observed result, and a minimal reproduction. If the issue involves a secret, redact the value before you send anything.

## Scope

PageHand runs a local Chromium profile and a local filesystem jail. Reports that matter include:

- A path escape from the download or artifact jail.
- A session or profile boundary bypass, including a resource id from another session.
- A downloaded file that is opened, executed, uploaded, or served by the server.
- A failure to verify POSIX `0600` or the Windows protected DACL before returning a path.
- A crash or recovery path that corrupts a profile, a recording, or the download ledger.
- A secret or page value written to audit, logs, traces, or evidence.
- A route, transport, or WebSocket path that reaches a private address, a metadata endpoint, or a disallowed origin.
- A denial of service that bypasses the configured file, byte, quota, event, or frame bounds.

## What PageHand already assumes

- The MCP client is trusted to call the tool surface it was given. The server still enforces session scoping, argument bounds, and the jail.
- The browser page is untrusted. File names, URLs, headers, bodies, frame payloads, and downloaded bytes are data.
- The local operator controls the profile directory, the download root, and the caps. A compromised local account is outside the model.
- A downloaded file is inert. PageHand does not scan it, open it, or execute it. The agent may read it with its own tools.
- Ephemeral contexts can leave a pre-save body in the Playwright OS temp directory. That path is outside the jail and the quota, and it is documented in ADR 0072.

## Disclosure

The maintainers will confirm the report, assess severity, and prepare a fix. Please keep the report private until a fixed release or an agreed disclosure date.
