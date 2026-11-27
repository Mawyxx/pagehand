"""Field-level schema validation — one field, one fail-closed contract."""

from __future__ import annotations

from pagehand.domain.extraction import (
    FIELD_KEYS,
    FIELD_TYPES,
    POLICIES,
    SOURCES,
    FieldSpec,
)
from pagehand.domain.extraction_support import (
    boolean,
    enum,
    identifier,
    invalid,
    mapping,
    optional_policy,
    reject_unknown,
    selector,
    text,
)
from pagehand.domain.regex import MAX_PATTERN, SafeRegex


def _values(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise invalid("schema.fields[].values must be an array")
    if len(value) > 64:
        raise invalid("schema.fields[].values is too large", limit=64)
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item or len(item) > 128:
            raise invalid("schema.fields[].values entries must be short non-empty strings")
        result.append(item)
    return tuple(result)


def _column(value: object, kind: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1000:
        raise invalid("schema.fields[].column must be an integer in 1..1000")
    if kind not in ("table", "grid"):
        raise invalid("column is only valid for table/grid")
    return value


def _group(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 99:
        raise invalid("field.regex_group must be an integer in 0..99")
    return value


def _source(value: object, attribute: object, name: str) -> tuple[str, str | None]:
    source = enum(value, "field.from", SOURCES, "text")
    resolved = text(attribute, "field.attribute", limit=128)
    if source == "attribute" and resolved is None:
        raise invalid("field.attribute is required when from=attribute", field=name)
    return source, resolved


def _currency(value: object, name: str) -> str | None:
    currency = text(value, "field.currency", limit=3)
    if currency is not None and (not currency.isalpha() or len(currency) != 3):
        raise invalid("field.currency must be a 3-letter code", field=name)
    return currency


def _regex(value: object) -> str | None:
    pattern = text(value, "field.regex", limit=MAX_PATTERN)
    if pattern is not None:
        SafeRegex.validate(pattern)
    return pattern


def _check_enum(field_type: str, values: tuple[str, ...], name: str) -> None:
    if field_type == "enum" and not values:
        raise invalid("enum field requires values", field=name)


def parse_field(raw: object, kind: str) -> FieldSpec:
    item = mapping(raw, "schema.fields[]")
    reject_unknown(item, FIELD_KEYS, "schema.fields[]")
    name = identifier(item.get("name"), "field.name", required=True)
    field_selector = selector(item.get("selector"), "field.selector", required=False)
    column = _column(item.get("column"), kind)
    if field_selector is None and column is None:
        if kind == "form":
            field_selector = f'[name="{name}"]'
        else:
            raise invalid("field requires selector or column", field=name)
    source, attribute = _source(item.get("from"), item.get("attribute"), name)
    field_type = enum(item.get("type"), "field.type", FIELD_TYPES, "string")
    values = _values(item.get("values"))
    _check_enum(field_type, values, name)
    return FieldSpec(
        name=name,
        selector=field_selector,
        column=column,
        source=source,
        attribute=attribute,
        type=field_type,
        required=boolean(item, "required", False),
        trim=boolean(item, "trim", True),
        regex=_regex(item.get("regex")),
        regex_group=_group(item.get("regex_group")),
        values=values,
        split=text(item.get("split"), "field.split", limit=16),
        join=text(item.get("join"), "field.join", limit=16),
        currency=_currency(item.get("currency"), name),
        sensitive=boolean(item, "sensitive", False),
        on_missing=optional_policy(item.get("on_missing"), POLICIES),
        on_invalid=optional_policy(item.get("on_invalid"), POLICIES),
    )
