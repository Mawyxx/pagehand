"""Auth challenge detection — surface CAPTCHA/MFA as an explicit block, never bypass."""

from __future__ import annotations

from pagehand.domain.model import Attributes, PageModel

_MARKERS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "cf-challenge",
    "cf-chl",
    "challenge-platform",
    "security check",
    "checking your browser",
    "just a moment",
    "attention required",
    "verify you are human",
    "i'm not a robot",
    "multi-factor",
    "one-time password",
)

_ATTRIBUTE_FIELDS = (
    "id",
    "name",
    "type",
    "href",
    "value",
    "placeholder",
    "autocomplete",
    "testid",
    "role",
    "aria_label",
    "aria_labelledby",
    "label",
    "title",
    "alt",
    "class_name",
    "form",
    "accept",
    "pattern",
    "min",
    "max",
    "step",
)


def _first_marker(haystacks: tuple[str, ...]) -> str | None:
    for text in haystacks:
        lowered = text.lower()
        for marker in _MARKERS:
            if marker in lowered:
                return text[:120]
    return None


def _attribute_text(attributes: Attributes) -> str:
    parts: list[str] = []
    for name in _ATTRIBUTE_FIELDS:
        value = getattr(attributes, name, None)
        if isinstance(value, str) and value:
            parts.append(value)
    return " ".join(parts)


def detect_auth_challenge(model: PageModel) -> str | None:
    """Why: full autonomy must stop with a named error instead of hanging.

    Frames and their URLs/names are part of the page: a benign parent with a
    `.../recaptcha` child frame is still a challenge. Title/alt/class markers
    are included because providers often hide the signal outside inner text.
    """
    text_blocks = tuple(block.text for block in model.text.blocks)
    frames = tuple(
        " ".join(part for part in (frame.id, frame.url, frame.name) if part)
        for frame in model.frames
    )
    elements: list[str] = []
    for element in model.elements:
        elements.append(
            " ".join(
                part
                for part in (
                    element.name,
                    element.text,
                    element.role,
                    element.attributes.href,
                    _attribute_text(element.attributes),
                )
                if part
            )
        )
    return _first_marker(
        (
            model.title,
            model.url,
            model.final_url,
            *frames,
            *text_blocks,
            *elements,
        )
    )
