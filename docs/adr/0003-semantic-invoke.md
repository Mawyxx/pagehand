# ADR 0003 — Forms as first-class objects and semantic invoke

## CONTEXT
bb-stack exposes buttons and forms separately. To register, the agent must read the
catalog, find the fields, issue `fill` actions, then `click` the submit button. This is
error-prone: field order, labels and button binding are implicit, and the agent cannot tell
which parameters a button accepts.

## OPTIONS
1. **Keep only low-level actions (`fill`, `click`).** Rejected: the agent must reconstruct
   form semantics on every page; easy to submit incomplete or wrong data.
2. **Expose a full DOM form API and let the agent drive it.** Rejected: still low-level,
   duplicated logic per page, no validation contract.
3. **First-class `Form` + semantic `page_invoke(element_id, values)` (chosen).** The model
   declares field names, types, constraints, options, submit binding; invoke plans, validates
   and executes.

## CHOICE
- `Form` contains typed `fields[]`, `submit[]`, `method`, `action`, `enctype`, validation.
- Element `actions[]` declares `submit(form_id)` / `navigate(href)` / `click`.
- `page_invoke`:
  1. resolve element and snapshot;
  2. derive operation from `actions`;
  3. map `values` by field name or element id, reject unknown keys;
  4. validate constraints, reject hidden/readonly by default;
  5. optionally `dry_run` return the plan;
  6. fill + submit/click, wait, re-snapshot, return result + diff.
- `page_act` remains for fine control and non-form interactions.

## REASON
The unit of agent intent is "register with these data", not "type into input 8". Modelling
the form once, with constraints, removes a whole class of wrong submissions and gives a
precise error when the caller supplies a field the form does not have.

## TRADE-OFF
Pages with custom JavaScript form components may not map cleanly to native form semantics.
Invoke refuses to guess (`FORM_NOT_BOUND`) and falls back to explicit low-level actions.
Hidden anti-CSRF fields are not filled by the caller, preserving the browser-as-actor rule.

## REVISIT-IF
Custom SPA forms dominate and native binding is rarely present. Then add explicit
component adapters (data attributes or a small page-side contract) rather than guessing
field proximity.
