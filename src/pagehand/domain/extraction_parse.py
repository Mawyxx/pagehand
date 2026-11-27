"""Schema-level validation — bounded, unknown-rejecting, deterministic."""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.extraction import (
    DEFAULT_ROWS,
    DEFAULT_ROWS_BY_KIND,
    MAX_CELL_CHARS,
    MAX_CELLS,
    MAX_FIELDS,
    MAX_ROWS,
    MAX_SCHEMA_BYTES,
    OPTION_KEYS,
    SCHEMA_KEYS,
    SCHEMA_VERSION,
    TOKEN_KEYS,
    ExtractSchema,
    canonical_json,
)
from pagehand.domain.extraction_field import parse_field
from pagehand.domain.extraction_support import (
    boolean,
    enum,
    identifier,
    invalid,
    mapping,
    reject_unknown,
    selector,
    text,
)


def _version(value: object) -> str:
    token = text(value, "schema.schema_version", limit=16)
    if token is None:
        return SCHEMA_VERSION
    head, _, tail = token.partition(".")
    if not tail or not head.isdigit() or not tail.isdigit():
        raise invalid("schema.schema_version must look like 0.1", value=token)
    return token


def _root(value: object) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return selector(value, "schema.root", required=False)
    token = mapping(value, "schema.root")
    reject_unknown(token, TOKEN_KEYS, "schema.root")
    root_selector = token.get("selector")
    element_id = token.get("element_id")
    if root_selector and element_id:
        raise invalid("schema.root takes selector or element_id, not both")
    if element_id:
        value_text = text(element_id, "schema.root.element_id", limit=128, required=True)
        return f'[data-pagehand-id="{value_text}"]'
    return selector(root_selector, "schema.root.selector", required=False)


def _row(value: object, kind: str) -> str | None:
    row = selector(value, "schema.row", required=kind == "list")
    if row is not None:
        return row
    return DEFAULT_ROWS_BY_KIND.get(kind)


def _options(raw: object) -> dict[str, object]:
    if raw is None:
        return {}
    options = mapping(raw, "schema.options")
    reject_unknown(options, OPTION_KEYS, "schema.options")
    return options


def _limit(options: dict[str, object], key: str, default: int, cap: int) -> int:
    value = options.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise invalid(f"options.{key} must be a positive integer")
    if value > cap:
        raise PageHandError(
            ErrorCode.EXTRACT_LIMIT,
            f"options.{key} exceeds the hard limit",
            details={"param": key, "value": value, "max": cap},
        )
    return value


def _dedupe(options: dict[str, object]) -> tuple[str, ...]:
    raw = options.get("dedupe_by")
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_FIELDS:
        raise invalid("options.dedupe_by must be an array of field names")
    names: list[str] = []
    for item in raw:
        names.append(identifier(item, "options.dedupe_by[]", required=True))
    return tuple(names)


def _header(raw: object) -> tuple[str, str | None]:
    if not raw:
        return "auto", None
    token = mapping(raw, "schema.header")
    reject_unknown(token, frozenset({"mode", "selector"}), "schema.header")
    mode = enum(token.get("mode"), "header.mode", ("auto", "none"), "auto")
    return mode, selector(token.get("selector"), "schema.header.selector", required=False)


def parse_schema(raw: object, *, include_sensitive: bool | None = None) -> ExtractSchema:
    document = mapping(raw, "schema")
    size = len(canonical_json(document).encode("utf-8"))
    if size > MAX_SCHEMA_BYTES:
        raise PageHandError(
            ErrorCode.EXTRACT_LIMIT,
            "schema exceeds 64 KB",
            details={"max_bytes": MAX_SCHEMA_BYTES, "actual": size},
        )
    reject_unknown(document, SCHEMA_KEYS, "schema")
    raw_fields = document.get("fields")
    if not isinstance(raw_fields, list) or not raw_fields:
        raise invalid("schema.fields must be a non-empty array")
    if len(raw_fields) > MAX_FIELDS:
        raise invalid("schema.fields exceeds 64 entries", count=len(raw_fields))
    kind = enum(
        document.get("kind"), "schema.kind", ("table", "grid", "list", "form", "page"), "table"
    )
    fields = tuple(parse_field(item, kind) for item in raw_fields)
    names = [field.name for field in fields]
    if len(set(names)) != len(names):
        raise invalid("schema.fields names must be unique")
    options = _options(document.get("options"))
    dedupe = _dedupe(options)
    unknown_dedupe = sorted(set(dedupe) - set(names))
    if unknown_dedupe:
        raise invalid("options.dedupe_by names unknown fields", fields=unknown_dedupe)
    header_mode, header_selector = _header(document.get("header"))
    sensitive = boolean(document, "include_sensitive", False)
    frame_id = text(document.get("frame_id"), "schema.frame_id", limit=128) or "f0"
    return ExtractSchema(
        kind=kind,
        fields=fields,
        root=_root(document.get("root")),
        row=_row(document.get("row"), kind),
        frame_id=frame_id,
        name=identifier(document.get("name"), "schema.name", required=False),
        schema_version=_version(document.get("schema_version")),
        header_mode=header_mode,
        header_selector=header_selector,
        max_rows=_limit(options, "max_rows", DEFAULT_ROWS, MAX_ROWS),
        max_cells=_limit(options, "max_cells", MAX_CELLS, MAX_CELLS),
        cell_max_chars=_limit(options, "cell_max_chars", MAX_CELL_CHARS, MAX_CELL_CHARS),
        skip_empty_rows=boolean(options, "skip_empty_rows", True),
        dedupe_by=dedupe,
        include_sensitive=sensitive if include_sensitive is None else include_sensitive,
    )
