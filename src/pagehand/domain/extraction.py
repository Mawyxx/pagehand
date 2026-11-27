"""Extraction schema DTO — canonical hash, version rules and registry records.

Why: the schema is the contract between the client and the page. The DTO is pure
data; validation lives in `extraction_parse` and runs before any page read
(A18/A42/K6).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from pagehand.domain.regex import MAX_PATTERN

SCHEMA_VERSION = "0.1"
MAX_SCHEMA_BYTES = 64 * 1024
MAX_FIELDS = 64
MAX_SELECTOR = 512
MAX_ROWS = 10_000
DEFAULT_ROWS = 1_000
MAX_CELLS = 10_000
MAX_CELL_CHARS = 8_000

KINDS = ("table", "grid", "list", "form", "page")
FIELD_TYPES = (
    "string",
    "number",
    "integer",
    "money",
    "date",
    "boolean",
    "url",
    "enum",
    "string[]",
)
POLICIES = ("error", "warn", "null", "skip_row")
SOURCES = ("text", "textContent", "attribute", "value", "href", "dataset", "count")

DEFAULT_ROWS_BY_KIND = {"table": "tbody tr", "grid": "[role=row]"}

SCHEMA_KEYS = frozenset(
    {
        "schema_version",
        "name",
        "kind",
        "root",
        "row",
        "header",
        "fields",
        "options",
        "frame_id",
        "include_sensitive",
    }
)
FIELD_KEYS = frozenset(
    {
        "name",
        "selector",
        "column",
        "from",
        "attribute",
        "type",
        "required",
        "trim",
        "regex",
        "regex_group",
        "values",
        "split",
        "join",
        "currency",
        "sensitive",
        "on_missing",
        "on_invalid",
    }
)
OPTION_KEYS = frozenset({"max_rows", "max_cells", "cell_max_chars", "skip_empty_rows", "dedupe_by"})
TOKEN_KEYS = frozenset({"selector", "element_id"})


def canonical_json(payload: object) -> str:
    """Why: a stable byte form is the only way a content hash is reproducible (A21)."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def schema_hash(payload: object) -> str:
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


@dataclass(frozen=True, slots=True)
class FieldSpec:
    name: str
    selector: str | None = None
    column: int | None = None
    source: str = "text"
    attribute: str | None = None
    type: str = "string"
    required: bool = False
    trim: bool = True
    regex: str | None = None
    regex_group: int = 0
    values: tuple[str, ...] = ()
    split: str | None = None
    join: str | None = None
    currency: str | None = None
    sensitive: bool = False
    on_missing: str | None = None
    on_invalid: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "selector": self.selector,
            "column": self.column,
            "from": self.source,
            "attribute": self.attribute,
            "type": self.type,
            "required": self.required,
            "trim": self.trim,
            "regex": self.regex,
            "regex_group": self.regex_group,
            "values": list(self.values),
            "split": self.split,
            "join": self.join,
            "currency": self.currency,
            "sensitive": self.sensitive,
            "on_missing": self.on_missing,
            "on_invalid": self.on_invalid,
        }


@dataclass(frozen=True, slots=True)
class ExtractSchema:
    kind: str
    fields: tuple[FieldSpec, ...]
    root: str | None = None
    row: str | None = None
    frame_id: str = "f0"
    name: str | None = None
    schema_version: str = SCHEMA_VERSION
    header_mode: str = "auto"
    header_selector: str | None = None
    max_rows: int = DEFAULT_ROWS
    max_cells: int = MAX_CELLS
    cell_max_chars: int = MAX_CELL_CHARS
    skip_empty_rows: bool = True
    dedupe_by: tuple[str, ...] = ()
    include_sensitive: bool = False

    def _hash_payload(self) -> dict[str, object]:
        """Content-addressed: name is a label, not extraction behavior (T-504)."""
        return {
            "schema_version": self.schema_version,
            "kind": self.kind,
            "root": self.root,
            "row": self.row,
            "header": {"mode": self.header_mode, "selector": self.header_selector},
            "fields": [field.to_dict() for field in self.fields],
            "options": {
                "max_rows": self.max_rows,
                "max_cells": self.max_cells,
                "cell_max_chars": self.cell_max_chars,
                "skip_empty_rows": self.skip_empty_rows,
                "dedupe_by": list(self.dedupe_by),
            },
            "frame_id": self.frame_id,
            "include_sensitive": self.include_sensitive,
        }

    @property
    def schema_hash(self) -> str:
        return schema_hash(self._hash_payload())

    def to_dict(self) -> dict[str, object]:
        payload = self._hash_payload()
        payload["name"] = self.name
        return payload


@dataclass(frozen=True, slots=True)
class SchemaRecord:
    name: str
    schema_hash: str
    version: int
    schema: dict[str, Any]
    saved_ms: int = 0

    def summary(self) -> dict[str, object]:
        kind = str(self.schema.get("kind", ""))
        fields = self.schema.get("fields")
        count = len(fields) if isinstance(fields, list) else 0
        return {
            "name": self.name,
            "schema_hash": self.schema_hash,
            "version": self.version,
            "kind": kind,
            "fields": count,
            "saved_ms": self.saved_ms,
        }

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "schema_hash": self.schema_hash,
            "version": self.version,
            "schema": self.schema,
        }


def parse_schema(raw: object, *, include_sensitive: bool | None = None) -> ExtractSchema:
    """Validate and normalise an inline schema (delegates to the rules module)."""
    from pagehand.domain.extraction_parse import parse_schema as validate

    return validate(raw, include_sensitive=include_sensitive)


# `MAX_PATTERN` is re-exported for schema tests and callers that bound regex text.
__all__ = [
    "DEFAULT_ROWS",
    "DEFAULT_ROWS_BY_KIND",
    "FIELD_KEYS",
    "FIELD_TYPES",
    "KINDS",
    "MAX_CELLS",
    "MAX_CELL_CHARS",
    "MAX_FIELDS",
    "MAX_PATTERN",
    "MAX_ROWS",
    "MAX_SCHEMA_BYTES",
    "MAX_SELECTOR",
    "OPTION_KEYS",
    "POLICIES",
    "SCHEMA_KEYS",
    "SCHEMA_VERSION",
    "SOURCES",
    "TOKEN_KEYS",
    "ExtractSchema",
    "FieldSpec",
    "SchemaRecord",
    "canonical_json",
    "parse_schema",
    "schema_hash",
]
