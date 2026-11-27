"""Element/text diff between snapshots (pure domain)."""

from __future__ import annotations

from dataclasses import dataclass

from pagehand.domain.model import PageModel


@dataclass(frozen=True, slots=True)
class PageDiff:
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[dict[str, object], ...] = ()
    text_added: tuple[str, ...] = ()
    text_removed: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "added": list(self.added),
            "removed": list(self.removed),
            "changed": list(self.changed),
            "text_added": list(self.text_added),
            "text_removed": list(self.text_removed),
        }


def diff_models(before: PageModel | None, after: PageModel) -> PageDiff:
    if before is None:
        return PageDiff(
            added=tuple(element.id for element in after.elements),
            text_added=tuple(block.id for block in after.text.blocks),
        )
    before_elements = {element.id: element for element in before.elements}
    after_elements = {element.id: element for element in after.elements}
    changed: list[dict[str, object]] = []
    for element_id in before_elements.keys() & after_elements.keys():
        old = before_elements[element_id]
        new = after_elements[element_id]
        fields = []
        if old.value.current != new.value.current:
            fields.append("value")
        if old.state.checked != new.state.checked:
            fields.append("checked")
        if old.state.selected != new.state.selected:
            fields.append("selected")
        if old.text != new.text:
            fields.append("text")
        if fields:
            changed.append({"id": element_id, "fields": fields})
    before_text = {block.id for block in before.text.blocks}
    after_text = {block.id for block in after.text.blocks}
    return PageDiff(
        added=tuple(after_elements.keys() - before_elements.keys()),
        removed=tuple(before_elements.keys() - after_elements.keys()),
        changed=tuple(changed),
        text_added=tuple(sorted(after_text - before_text)),
        text_removed=tuple(sorted(before_text - after_text)),
    )


def suggested_actions(model: PageModel) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for element in model.elements:
        if not element.state.visible or not element.state.enabled:
            continue
        if element.kind == "link":
            result.append(
                {
                    "id": element.id,
                    "op": "invoke",
                    "label": element.name or element.text,
                    "risk": "low",
                }
            )
        elif element.kind in {"submit", "button"}:
            result.append(
                {
                    "id": element.id,
                    "op": "invoke",
                    "label": element.name or element.text,
                    "risk": "medium",
                }
            )
        if len(result) >= 20:
            break
    return result
