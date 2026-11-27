"""Error hints — every named failure gets one concrete next step.

Why: a dead-end error forces the agent to guess. Hints are static policy text
(never page content) and the suggested tool is from the registered surface
(core 16 + state 3 + network 4; T-254, ERGONOMICS §5).
"""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.interfaces.mcp.contract import TOOLS

_FALLBACK = ("read the page again, then retry with a fresh element id", "page_read")

HINTS: dict[ErrorCode, tuple[str, str]] = {
    ErrorCode.BROWSER_UNAVAILABLE: ("start a session before any page operation", "page_session"),
    ErrorCode.BROWSER_CRASHED: ("reopen the session; the tab is gone", "page_session"),
    ErrorCode.BROWSER_DEGRADED: ("reopen the session and retry the step", "page_session"),
    ErrorCode.PAGE_NAVIGATION_FAILED: ("check the URL, then navigate again", "page_nav"),
    ErrorCode.PAGE_SNAPSHOT_FAILED: ("retry the read; the page was mid-update", "page_read"),
    ErrorCode.SESSION_NOT_FOUND: ("open a session before calling page tools", "page_session"),
    ErrorCode.SESSION_EXPIRED: ("open a new session; the old one is gone", "page_session"),
    ErrorCode.SESSION_BUSY: ("wait for the running call or close the session", "page_session"),
    ErrorCode.PROFILE_NOT_FOUND: ("open the session first; it creates the profile", "page_session"),
    ErrorCode.PROFILE_BUSY: (
        "close the existing session for this profile, then open it again",
        "page_session",
    ),
    ErrorCode.PROFILE_ARCHIVED: (
        "inspect the profile lifecycle; archived/deleted profiles cannot be opened",
        "page_profile",
    ),
    ErrorCode.PROFILE_CONFLICT: (
        "use a fresh profile name or the existing id",
        "page_profile",
    ),
    ErrorCode.SESSION_LEASED: (
        "wait for the lease to expire or use the owning session",
        "page_session",
    ),
    ErrorCode.SESSION_PAUSED: ("resume the paused session first", "page_session"),
    ErrorCode.ORIGIN_NOT_ALLOWED: ("navigate inside the profile origin allowlist", "page_nav"),
    ErrorCode.STATE_CORRUPT: (
        "restore a valid checkpoint or export; do not edit ciphertext",
        "page_session",
    ),
    ErrorCode.STATE_VERSION_UNSUPPORTED: (
        "use a build that understands this state version",
        "page_capabilities",
    ),
    ErrorCode.STALE_CHECKPOINT: ("recover the latest checkpoint instead", "page_session"),
    ErrorCode.CHECKPOINT_FAILED: (
        "enable state persistence or free space, then checkpoint again",
        "page_session",
    ),
    ErrorCode.STORAGE_TOO_LARGE: (
        "prune named origins/carriers or raise the budget explicitly",
        "page_storage",
    ),
    ErrorCode.STATE_WRITE_FAILED: (
        "check the database/key backend, then retry the checkpoint",
        "page_session",
    ),
    ErrorCode.KEY_MISMATCH: (
        "use the key/passphrase that sealed this data; never retry with plaintext",
        "page_profile",
    ),
    ErrorCode.KEY_BACKEND_UNAVAILABLE: (
        "configure keyring, a sealed key file or the dev env backend",
        "page_profile",
    ),
    ErrorCode.KEYRING_UNAVAILABLE: ("use the encrypted_file backend", "page_profile"),
    ErrorCode.SECRET_ORIGIN_MISMATCH: (
        "issue the secret for the current origin; do not send it cross-origin",
        "page_secret",
    ),
    ErrorCode.SECRET_HANDLE_INVALID: (
        "add a fresh secret handle; handles are single-use and expire",
        "page_secret",
    ),
    ErrorCode.AUTH_STALE: ("re-authenticate; the restored auth evidence is stale", "page_handoff"),
    ErrorCode.AUTH_CONFLICT: ("resolve the conflicting auth handoff first", "page_handoff"),
    ErrorCode.IDB_EXPORT_UNSUPPORTED: (
        "use a persistent context for IndexedDB/cache, or export cookies/localStorage",
        "page_storage",
    ),
    ErrorCode.DB_SCHEMA_UNSUPPORTED: (
        "restore a compatible database backup; do not downgrade in place",
        "page_capabilities",
    ),
    ErrorCode.HANDOFF_BUSY: ("wait for the active handoff to finish", "page_handoff"),
    ErrorCode.HANDOFF_TIMEOUT: ("request a new handoff", "page_handoff"),
    ErrorCode.HANDOFF_ABORTED: ("request a new handoff", "page_handoff"),
    ErrorCode.HANDOFF_CANCELLED: ("request a new handoff", "page_handoff"),
    ErrorCode.HANDOFF_TOKEN_INVALID: ("request a fresh handoff token", "page_handoff"),
    ErrorCode.HANDOFF_DENIED: ("continue autonomously or ask for a new handoff", "page_handoff"),
    ErrorCode.HANDOFF_FAILED: ("inspect the failure and request a new handoff", "page_handoff"),
    ErrorCode.HANDOFF_RESULT_EXPIRED: ("request a new handoff result", "page_handoff"),
    ErrorCode.DOWNLOAD_NOT_FOUND: (
        "list downloads in this session; ids are session-scoped",
        "page_capture",
    ),
    ErrorCode.DOWNLOAD_NOT_READY: (
        "wait for the download to complete, then save it",
        "page_wait_for",
    ),
    ErrorCode.DOWNLOAD_BLOCKED: (
        "enable the capture profile/policy or delete files first",
        "page_capture",
    ),
    ErrorCode.DOWNLOAD_TOO_LARGE: (
        "raise download_max_bytes or pick a smaller file",
        "page_capture",
    ),
    ErrorCode.DOWNLOAD_LIMIT: ("delete downloads or raise the quota/file cap", "page_capture"),
    ErrorCode.DOWNLOAD_FAILED: ("retry the download from the page", "page_capture"),
    ErrorCode.DOWNLOAD_SAVE_FAILED: ("free disk space or retry the save", "page_capture"),
    ErrorCode.DOWNLOAD_PATH_INVALID: (
        "pass a plain leaf name; separators, '..' and reserved names are refused",
        "page_capture",
    ),
    ErrorCode.CONFIG_INVALID: ("fix the environment configuration and restart", "page_meta"),
    ErrorCode.LIMIT_EXCEEDED: ("lower the parameter inside the documented bounds", "page_read"),
    ErrorCode.POLICY_BLOCKED: ("use an allowed action or hand off to a human", "page_capabilities"),
    ErrorCode.NAVIGATION_IN_PROGRESS: ("wait for the page to settle, then retry", "page_wait_for"),
    ErrorCode.EXECUTION_CONTEXT_DESTROYED: (
        "read the page again; the document changed under the call",
        "page_read",
    ),
    ErrorCode.PAGE_NOT_READY: ("wait for the ready state, then retry", "page_wait_for"),
    ErrorCode.TEXT_UNAVAILABLE: ("read the outline or snapshot instead of text", "page_read"),
    ErrorCode.NAVIGATION_TIMEOUT: ("retry navigation or wait for network idle", "page_nav"),
    ErrorCode.NAVIGATION_NOT_OBSERVED: ("read the page to confirm where it landed", "page_read"),
    ErrorCode.ACTION_TIMEOUT: ("wait for the target, then retry the action", "page_wait_for"),
    ErrorCode.ACTION_OUTCOME_UNKNOWN: (
        "reconcile the outcome before resubmitting",
        "page_reconcile",
    ),
    ErrorCode.WAIT_TIMEOUT: ("widen the condition or raise timeout_ms", "page_wait_for"),
    ErrorCode.TARGET_MISMATCH: ("re-read the page and pick a current element id", "page_read"),
    ErrorCode.UNSTABLE_PAGE: ("wait for the page to settle, then read again", "page_wait_for"),
    ErrorCode.CURSOR_INVALID: ("drop the cursor and request a fresh read", "page_read"),
    ErrorCode.REVISION_EXPIRED: ("take a new snapshot; the baseline is gone", "page_read"),
    ErrorCode.SNAPSHOT_STALE: ("read the page again and use the new snapshot_id", "page_read"),
    ErrorCode.SCHEMA_INVALID: (
        "fix the schema fields/types/policies and retry",
        "page_capabilities",
    ),
    ErrorCode.SCHEMA_NOT_FOUND: ("save or inline the schema before extracting", "page_extract"),
    ErrorCode.EXTRACT_SENSITIVE_BLOCKED: (
        "declare the field sensitive explicitly or leave it masked",
        "page_extract",
    ),
    ErrorCode.EXTRACT_LIMIT: ("lower max_rows/max_cells or split the schema", "page_extract"),
    ErrorCode.EXTRACT_REGEX_TIMEOUT: (
        "simplify the regex or shorten the value",
        "page_extract",
    ),
    ErrorCode.EXTRACT_ROOT_NOT_FOUND: (
        "read the page and pick an existing root selector",
        "page_read",
    ),
    ErrorCode.EXTRACT_TYPE_INVALID: (
        "fix the value or choose an on_missing/on_invalid policy",
        "page_extract",
    ),
    ErrorCode.EXTRACT_TIMEOUT: ("retry after the page settles", "page_wait_for"),
    ErrorCode.ELEMENT_NOT_FOUND: ("read the page and pick an existing id", "page_read"),
    ErrorCode.ELEMENT_AMBIGUOUS: (
        "use the stable element_id instead of a loose query",
        "page_read",
    ),
    ErrorCode.ELEMENT_NOT_ACTIONABLE: (
        "wait for the element to become visible and enabled, then retry",
        "page_wait_for",
    ),
    ErrorCode.FORM_INVALID: ("fill the required fields, then invoke again", "page_invoke"),
    ErrorCode.FIELD_UNKNOWN: ("read the form fields and use a declared name", "page_read"),
    ErrorCode.FIELD_HIDDEN: ("reveal the field or pass allow_hidden", "page_invoke"),
    ErrorCode.FORM_NOT_BOUND: ("target a control bound to the form", "page_read"),
    ErrorCode.AUTH_REQUIRED: ("hand off for authentication, then resume", "page_handoff"),
    ErrorCode.FRAME_UNAVAILABLE: ("read the frames and target an available frame", "page_read"),
    ErrorCode.SHADOW_ROOT_CLOSED: (
        "use visible controls; closed roots are unreadable",
        "page_read",
    ),
    ErrorCode.RETRY_BUDGET_EXCEEDED: ("stop retrying; inspect the page state first", "page_read"),
    ErrorCode.TASK_NOT_FOUND: ("start the task before reading its status", "page_task"),
    ErrorCode.JOB_NOT_FOUND: ("start the job before reading its result", "page_job"),
    ErrorCode.IDEMPOTENCY_CONFLICT: (
        "use a new idempotency key for a different payload",
        "page_reconcile",
    ),
    ErrorCode.HANDOFF_DISABLED: ("continue autonomously; handoff is disabled", "page_capabilities"),
    ErrorCode.HANDOFF_UNAVAILABLE: ("retry handoff or continue autonomously", "page_handoff"),
    ErrorCode.TOOL_DISABLED: ("use a tool enabled by the current toolset", "page_capabilities"),
    ErrorCode.TOOL_ACTION_INVALID: (
        "use one of the documented actions or modes",
        "page_capabilities",
    ),
    ErrorCode.NETWORK_RECORD_NOT_FOUND: (
        "list the journal first; the request_id is not in this session",
        "page_net",
    ),
    ErrorCode.NETWORK_RECORD_EXPIRED: (
        "read a newer window; the ring evicted or the tab cleared this record",
        "page_net",
    ),
    ErrorCode.NETWORK_STREAM_NOT_FOUND: (
        "list connections in this session and use a returned connection_id",
        "page_ws",
    ),
    ErrorCode.NETWORK_STREAM_CLOSED: (
        "open a new connection; a closed stream cannot be written",
        "page_ws",
    ),
    ErrorCode.ROUTE_NOT_FOUND: (
        "list the rules in this scope and remove a current rule id",
        "page_route",
    ),
    ErrorCode.ROUTE_DUPLICATE: (
        "pick a new rule id or clear the active rule first",
        "page_route",
    ),
    ErrorCode.ROUTE_SCOPE_INVALID: (
        "use tab/session/profile; a profile rule needs persist=true",
        "page_route",
    ),
    ErrorCode.ROUTE_HEADER_FORBIDDEN: (
        "use Basic auth/proxy settings for credentials, not a header rule",
        "page_transport",
    ),
    ErrorCode.PROXY_UNAVAILABLE: (
        "fix the proxy or set fallback_direct explicitly; a failure never goes direct silently",
        "page_transport",
    ),
    ErrorCode.TLS_CLIENT_CERT_INVALID: (
        "use a valid client certificate inside the jail; expired/mismatched fails closed",
        "page_transport",
    ),
    ErrorCode.HTTP_AUTH_UNSUPPORTED: (
        "use Basic auth; the engine does not support this scheme",
        "page_transport",
    ),
    ErrorCode.RATE_LIMITED: (
        "stop retrying and wait for the Retry-After window",
        "page_transport",
    ),
    ErrorCode.ROBOTS_DISALLOWED: (
        "respect the policy or turn robots off explicitly; the path stays blocked",
        "page_transport",
    ),
    ErrorCode.INTERNAL_ERROR: ("retry once, then report the failure", "page_meta"),
}


def hint_for(code: ErrorCode) -> tuple[str, str]:
    hint, tool = HINTS.get(code, _FALLBACK)
    return hint, tool if tool in TOOLS else "page_capabilities"


def apply_hint(error: PageHandError) -> PageHandError:
    """Attach the static hint once; never overwrite an explicit hint."""
    if error.hint and error.suggested_tool and error.suggested_tool in TOOLS:
        return error
    hint, tool = hint_for(error.code)
    return PageHandError(
        error.code,
        error.message,
        retryable=error.retryable,
        details=error.details,
        hint=error.hint or hint,
        suggested_tool=error.suggested_tool or tool,
        context=error.context,
    )
