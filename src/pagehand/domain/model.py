"""PageModel and DTOs — pure domain types, no I/O."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

from pagehand.domain.attributes import Attributes as Attributes
from pagehand.domain.versions import SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class Viewport:
    width: int = 1280
    height: int = 720
    scale: float = 1.0


@dataclass(frozen=True, slots=True)
class Scroll:
    x: int = 0
    y: int = 0
    height: int = 0


@dataclass(frozen=True, slots=True)
class Redirect:
    url: str
    status: int


@dataclass(frozen=True, slots=True)
class Navigation:
    navigation_id: str
    from_url: str = ""
    to_url: str = ""
    status: int = 0
    redirects: tuple[Redirect, ...] = ()
    ready_state: str = "complete"
    duration_ms: int = 0
    settled_by: str = "dom_quiet"
    retry_after: str | None = None  # raw Retry-After observation (T-876)


@dataclass(frozen=True, slots=True)
class Frame:
    id: str
    url: str = ""
    name: str = ""
    status: str = "ok"
    parent_id: str | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ElementState:
    visible: bool = True
    in_viewport: bool = True
    enabled: bool = True
    checked: bool | None = None
    selected: bool | None = None
    readonly: bool = False
    required: bool = False


@dataclass(frozen=True, slots=True)
class Value:
    present: bool = False
    current: str | None = None
    masked: bool = False


@dataclass(frozen=True, slots=True)
class Option:
    value: str | None
    label: str
    disabled: bool = False
    selected: bool = False


@dataclass(frozen=True, slots=True)
class Constraints:
    required: bool = False
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    min: str | None = None
    max: str | None = None
    step: str | None = None
    accept: str | None = None
    multiple: bool = False


@dataclass(frozen=True, slots=True)
class Bindings:
    form_id: str | None = None
    field_name: str | None = None
    group_id: str | None = None
    label_for: str | None = None
    controls: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ElementAction:
    op: str
    form_id: str | None = None
    label: str | None = None


@dataclass(frozen=True, slots=True)
class Target:
    href: str | None = None
    action: str | None = None
    method: str | None = None
    enctype: str | None = None
    download: str | None = None


@dataclass(frozen=True, slots=True)
class Element:
    id: str
    ref: int
    kind: str
    role: str | None
    tag: str
    name: str | None
    text: str
    state: ElementState
    attributes: Attributes
    value: Value = field(default_factory=Value)
    constraints: Constraints = field(default_factory=Constraints)
    options: tuple[Option, ...] = ()
    bindings: Bindings = field(default_factory=Bindings)
    actions: tuple[ElementAction, ...] = ()
    target: Target = field(default_factory=Target)
    frame_id: str = "f0"
    stability: str = "high"
    selector: str | None = None

    @property
    def id_stability(self) -> str:
        return self.stability

    def __post_init__(self) -> None:
        """A masked/secret field owns one invariant: no value or text survives.

        The adapter masks at the source; this is the last line so no view can
        re-expose a credential. A present secret is represented by `***`.
        """
        secret_bound = self.value.masked or str(self.attributes.type or "").lower() == "password"
        if not secret_bound:
            return
        if self.attributes.value is not None:
            object.__setattr__(self, "attributes", replace(self.attributes, value=None))
        if not self.value.masked or self.value.current is not None:
            object.__setattr__(
                self,
                "value",
                Value(present=self.value.present, current=None, masked=True),
            )
        if "***" not in self.text:
            object.__setattr__(self, "text", "***" if self.value.present or self.text else "")
        if self.options:
            # A select bound to a secret must not leak candidate values either.
            blanked = tuple(replace(o, value=None, label="") for o in self.options)
            object.__setattr__(self, "options", blanked)

    def is_actionable(self) -> bool:
        """Why: actionability is a domain invariant, not a browser detail."""
        return self.state.visible and self.state.enabled and not self.state.readonly


@dataclass(frozen=True, slots=True)
class Field:
    element_id: str
    name: str | None
    type: str
    required: bool = False
    value: Value = field(default_factory=Value)
    constraints: Constraints = field(default_factory=Constraints)
    options: tuple[Option, ...] = ()
    hidden: bool = False
    readonly: bool = False
    disabled: bool = False


@dataclass(frozen=True, slots=True)
class FormValidation:
    native: bool = True
    novalidate: bool = False


@dataclass(frozen=True, slots=True)
class FormDescriptor:
    key: str
    id: str | None = None
    name: str | None = None
    action: str | None = None
    method: str | None = None
    enctype: str | None = None
    novalidate: bool = False


@dataclass(frozen=True, slots=True)
class Form:
    id: str
    name: str | None
    action: str | None
    method: str | None
    enctype: str | None
    fields: tuple[Field, ...] = ()
    submit: tuple[str, ...] = ()
    reset: tuple[str, ...] = ()
    validation: FormValidation = field(default_factory=FormValidation)


@dataclass(frozen=True, slots=True)
class TextBlock:
    id: str
    kind: str
    tag: str
    text: str
    frame_id: str = "f0"
    element_ids: tuple[str, ...] = ()
    order: int = 0
    duplicate_of: str | None = None
    level: int | None = None
    rowspan: int | None = None
    colspan: int | None = None


@dataclass(frozen=True, slots=True)
class TextModel:
    blocks: tuple[TextBlock, ...] = ()
    total_chars: int = 0
    unavailable_reason: str | None = None
    empty: bool = False


@dataclass(frozen=True, slots=True)
class ConsoleSummary:
    errors: int = 0
    warnings: int = 0


@dataclass(frozen=True, slots=True)
class PageError:
    message: str
    url: str = ""
    line: int = 0
    column: int = 0


@dataclass(frozen=True, slots=True)
class Counts:
    elements: int = 0
    text_blocks: int = 0
    frames: int = 0
    shadow_open: int = 0
    shadow_closed: int = 0


@dataclass(frozen=True, slots=True)
class PageModel:
    session_id: str
    snapshot_id: str
    url: str
    final_url: str
    title: str = ""
    http_status: int = 0
    ready_state: str = "complete"
    stable: bool = True
    viewport: Viewport = field(default_factory=Viewport)
    scroll: Scroll = field(default_factory=Scroll)
    navigation: Navigation | None = None
    frames: tuple[Frame, ...] = ()
    elements: tuple[Element, ...] = ()
    forms: tuple[Form, ...] = ()
    text: TextModel = field(default_factory=TextModel)
    console: ConsoleSummary = field(default_factory=ConsoleSummary)
    counts: Counts = field(default_factory=Counts)
    page_errors: tuple[PageError, ...] = ()
    trace_seq: int = 0
    warnings: tuple[str, ...] = ()
    created_at: str = ""
    page_revision: str = ""
    revision: dict[str, object] = field(default_factory=dict)
    cached: bool = False
    cache_reason: str = ""
    schema_version: str = SCHEMA_VERSION
    untrusted: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def text_summary(self) -> str:
        reason = self.text.unavailable_reason
        if reason:
            return f"TEXT_UNAVAILABLE({reason})"
        return "\n".join(f"{block.kind}: {block.text}" for block in self.text.blocks)
