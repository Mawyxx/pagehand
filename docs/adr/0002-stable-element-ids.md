# ADR 0002 — Stable element IDs plus ephemeral refs

## CONTEXT
bb-stack assigns `data-bb-ref = 1..N` on every snapshot. The agent can click by number,
but the number is an ordinal: it changes when the page re-renders, when elements are added,
or when a different viewport is used. The user's requirement is that every button has an
ID that can be referenced reliably.

## OPTIONS
1. **Keep ordinal refs only.** Rejected: no identity across snapshots; stale-ref errors on
   any DOM change; impossible to build a durable action plan.
2. **Use CSS/XPath as the public handle.** Rejected: brittle, leaks structure, sensitive to
   class churn, unsafe to log at scale.
3. **Content-addressed stable id + ephemeral ref (chosen).** `el_<hash>` derived from a
   stable anchor; `ref` remains a per-snapshot UI ordinal for overlays.

## CHOICE
- Anchor priority: `id` → `data-testid` → `name` → `aria-label`/label → `href` → placeholder
  → accessible name → DOM path.
- Ignore generated ids (React `:r…:`, Ember, random hex/UUID).
- Hash `(frame, shadow, tag, role, anchor_kind, anchor_value, occurrence, form_scope)`.
- Expose `id_stability` (`high|medium|low`).
- `ref` is valid only with the matching `snapshot_id`; `id` is always re-resolved.

## REASON
An opaque stable id is safe to store, replay and log, and it lets the agent say "click the
Register button" rather than "click number 7, which may now be Cancel". The hash is
deterministic across runs and sessions for the same DOM contract.

## TRADE-OFF
Low-stability elements (no stable anchor) can still change id. Hash computation costs a
small amount per element. The model must expose confidence so the agent can prefer stable
targets.

## REVISIT-IF
Pages increasingly use opaque generated ids and no test attributes, making DOM-path
fallback dominant. Then add a visual-semantic fingerprint (label + role + neighborhood) as
an additional identity signal.
