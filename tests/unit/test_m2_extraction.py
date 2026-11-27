"""S3 unit — schema DTO, canonical hash, coercion, SafeRegex, index staleness."""

from __future__ import annotations

import pytest

from pagehand.adapters.memory.schemas import MemorySchemaStore
from pagehand.application.extract_index import ExtractionIndex, IndexEntry
from pagehand.application.extract_result import fit_result, verify_cached
from pagehand.application.extract_rows import build_rows
from pagehand.application.schemas import SchemaRegistry
from pagehand.application.session import Session
from pagehand.domain.coerce import (
    coerce,
    invalid_policy,
    is_auto_sensitive,
    missing_policy,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.extraction import (
    MAX_SCHEMA_BYTES,
    FieldSpec,
    SchemaRecord,
    canonical_json,
    parse_schema,
    schema_hash,
)
from pagehand.domain.regex import SafeRegex
from pagehand.ports.browser import CellRaw, RowRaw, RowsRaw
from tests.fakes.browser import FakePage
from tests.fakes.clock import FakeClock


def _session(session_id: str = "s_1") -> Session:
    return Session(
        session_id=session_id,
        profile_id="p",
        owner_id="a",
        page=FakePage(),
        tab_id="tab_1",
        created_ms=0,
        last_seen_ms=0,
    )


def _table_schema(**overrides: object) -> dict[str, object]:
    schema: dict[str, object] = {
        "kind": "table",
        "root": "table#prices",
        "row": "tbody tr",
        "fields": [{"name": "title", "selector": "td:nth-child(1)"}],
    }
    schema.update(overrides)
    return schema


def test_t357_coercion_types() -> None:
    money = coerce(FieldSpec(name="price", type="money", currency="USD"), "$19.99")
    assert money.ok is True
    assert money.value == {"amount": "19.99", "currency": "USD"}

    date = coerce(FieldSpec(name="day", type="date"), "2026-11-06")
    assert date.value == "2026-11-06"

    boolean = coerce(FieldSpec(name="flag", type="boolean"), "yes")
    assert boolean.value is True

    url = coerce(FieldSpec(name="link", type="url"), "/plans/x", base_url="https://a.test")
    assert url.value == "https://a.test/plans/x"

    enum = coerce(FieldSpec(name="status", type="enum", values=("active", "inactive")), "active")
    assert enum.value == "active"

    array = coerce(FieldSpec(name="tags", type="string[]"), "a;b")
    assert array.value == ["a", "b"]

    number = coerce(FieldSpec(name="n", type="number"), "19.99")
    assert number.value == pytest.approx(19.99)

    integer = coerce(FieldSpec(name="i", type="integer"), "7")
    assert integer.value == 7


def test_t358_missing_and_invalid_policies() -> None:
    required = FieldSpec(name="title", required=True)
    optional = FieldSpec(name="note")
    assert coerce(required, "").reason == "missing"
    assert missing_policy(required) == "error"
    assert missing_policy(optional) == "null"
    assert invalid_policy(FieldSpec(name="n", type="number", on_invalid="warn")) == "warn"
    assert invalid_policy(FieldSpec(name="n", type="number")) == "error"

    invalid = coerce(FieldSpec(name="n", type="number"), "not-a-number")
    assert invalid.ok is False
    assert invalid.reason == "invalid"

    wrong = coerce(FieldSpec(name="b", type="boolean"), "maybe")
    assert wrong.ok is False


def test_t504_canonical_hash_is_order_independent() -> None:
    left = {
        "kind": "table",
        "fields": [
            {"name": "title", "selector": "td", "type": "string"},
            {"name": "price", "selector": "td.price", "type": "money"},
        ],
        "root": "table",
    }
    right = {
        "fields": [
            {"type": "string", "selector": "td", "name": "title"},
            {"type": "money", "name": "price", "selector": "td.price"},
        ],
        "root": "table",
        "kind": "table",
    }
    assert canonical_json(left) == canonical_json(right)
    assert schema_hash(left) == schema_hash(right)
    parsed = parse_schema(left)
    assert parsed.schema_hash == parse_schema(right).schema_hash


def test_t504_registry_version_stable_until_content_changes() -> None:
    registry = SchemaRegistry(MemorySchemaStore(), FakeClock())
    session = _session()
    first = registry.save(session, "prices", _table_schema())
    same = registry.save(
        session,
        "prices",
        {
            "root": "table#prices",
            "kind": "table",
            "row": "tbody tr",
            "fields": [{"selector": "td:nth-child(1)", "name": "title"}],
        },
    )
    assert same.schema_hash == first.schema_hash
    assert same.version == first.version

    changed = registry.save(
        session,
        "prices",
        _table_schema(fields=[{"name": "title", "selector": "td"}, {"name": "price", "column": 2}]),
    )
    assert changed.schema_hash != first.schema_hash
    assert changed.version == first.version + 1


def test_t505_selector_and_regex_bounds_rejected() -> None:
    too_long = "a" * 513
    with pytest.raises(PageHandError) as selector_error:
        parse_schema(_table_schema(fields=[{"name": "title", "selector": too_long}]))
    assert selector_error.value.code is ErrorCode.SCHEMA_INVALID

    nested = _table_schema(fields=[{"name": "title", "selector": "td", "regex": "(a+)+$"}])
    with pytest.raises(PageHandError) as regex_error:
        parse_schema(nested)
    assert regex_error.value.code is ErrorCode.SCHEMA_INVALID

    backref = _table_schema(fields=[{"name": "title", "selector": "td", "regex": r"(a)\1"}])
    with pytest.raises(PageHandError) as backref_error:
        parse_schema(backref)
    assert backref_error.value.code is ErrorCode.SCHEMA_INVALID


def test_t505_unknown_schema_key_rejected() -> None:
    with pytest.raises(PageHandError) as error:
        parse_schema(_table_schema(bogus="x"))
    assert error.value.code is ErrorCode.SCHEMA_INVALID
    assert "bogus" in str(error.value.details)


def test_schema_over_limit_is_extract_limit() -> None:
    fields = [
        {"name": f"f{index}", "selector": "a" * 512, "regex": "b" * 512} for index in range(64)
    ]
    with pytest.raises(PageHandError) as error:
        parse_schema(_table_schema(fields=fields))
    assert error.value.code is ErrorCode.EXTRACT_LIMIT
    assert error.value.details["max_bytes"] == MAX_SCHEMA_BYTES


def test_t363_regex_timeout_is_deterministic() -> None:
    safe = SafeRegex("a" * 512)
    with pytest.raises(PageHandError) as error:
        safe.search("b" * 8000)
    assert error.value.code is ErrorCode.EXTRACT_REGEX_TIMEOUT

    with pytest.raises(PageHandError) as too_long:
        SafeRegex("abc").search("x" * 8001)
    assert too_long.value.code is ErrorCode.EXTRACT_REGEX_TIMEOUT


def test_safe_regex_matches_and_bounds_matches() -> None:
    safe = SafeRegex(r"(\d+)", group=1)
    assert safe.search("price 19.99") == "19"
    assert safe.find_all("1 2 3", limit=2) == ("1", "2")
    assert safe.search("no digits") is None


def test_sensitive_auto_detection() -> None:
    assert is_auto_sensitive("password", "") is True
    assert is_auto_sensitive("access_token", "") is True
    assert is_auto_sensitive("card_number", "") is True
    assert is_auto_sensitive("title", "td:nth-child(1)") is False
    assert is_auto_sensitive("code", "input[type=password]") is True


def test_t364_index_marks_stale_rows() -> None:
    index = ExtractionIndex()
    entry = IndexEntry(
        element_id="ex_row_abc",
        selector="tbody tr:nth-child(1)",
        frame_id="f0",
        revision="rev1",
    )
    index.register([entry])
    assert index.lookup("ex_row_abc", revision="rev1") == entry
    with pytest.raises(PageHandError) as error:
        index.lookup("ex_row_abc", revision="rev2")
    assert error.value.code is ErrorCode.SNAPSHOT_STALE


def _rows(*rows: dict[str, str]) -> RowsRaw:
    return RowsRaw(
        rows=tuple(
            RowRaw(
                index=index,
                selector=f"tr:nth-child({index + 1})",
                cells=tuple(
                    CellRaw(name=name, value=value, selector="td") for name, value in row.items()
                ),
            )
            for index, row in enumerate(rows)
        )
    )


def _table(*fields: dict[str, object], options: dict[str, object] | None = None) -> object:
    schema: dict[str, object] = {
        "kind": "table",
        "root": "table",
        "row": "tr",
        "fields": list(fields),
    }
    if options is not None:
        schema["options"] = options
    return parse_schema(schema)


def test_t358_policies_warn_null_skip_row_and_required_error() -> None:
    warn = _table(
        {"name": "title", "selector": "td"},
        {"name": "score", "selector": "td", "type": "number", "on_invalid": "warn"},
    )
    outcome = build_rows(warn, _rows({"title": "A", "score": "nope"}), "rev", frame_id="f0")
    assert outcome.rows[0]["values"]["score"] is None
    assert any(item["code"] == "FIELD_INVALID" for item in outcome.warnings)

    required = _table({"name": "title", "selector": "td", "required": True})
    with pytest.raises(PageHandError) as error:
        build_rows(required, _rows({}), "rev", frame_id="f0")
    assert error.value.code is ErrorCode.EXTRACT_TYPE_INVALID

    skip = _table({"name": "title", "selector": "td", "on_missing": "skip_row"})
    dropped = build_rows(skip, _rows({"title": "A"}, {}), "rev", frame_id="f0")
    assert len(dropped.rows) == 1
    assert any(item["code"] == "SKIP_ROW" for item in dropped.warnings)

    blank = build_rows(_table({"name": "title", "selector": "td"}), _rows({}), "rev", frame_id="f0")
    assert blank.rows == ()


def test_t360_cell_truncation_and_dedupe() -> None:
    schema = _table(
        {"name": "title", "selector": "td"},
        options={"cell_max_chars": 10, "dedupe_by": ["title"]},
    )
    outcome = build_rows(
        schema,
        _rows({"title": "x" * 50}, {"title": "x" * 50}),
        "rev",
        frame_id="f0",
    )
    assert len(outcome.rows) == 1
    assert len(str(outcome.rows[0]["values"]["title"])) == 10
    assert outcome.truncated is True
    codes = {item["code"] for item in outcome.warnings}
    assert {"CELL_TRUNCATED", "DEDUPED"} <= codes


def test_coercion_edges_and_money_formats() -> None:
    assert coerce(FieldSpec(name="n", type="number"), "1,234").value == 1234.0
    assert coerce(FieldSpec(name="n", type="number"), "9" * 20).ok is False
    assert coerce(FieldSpec(name="i", type="integer"), "9007199254740993").ok is False
    money = coerce(FieldSpec(name="m", type="money"), "$1,234.56")
    assert money.value == {"amount": "1234.56", "currency": "USD"}
    eur = coerce(FieldSpec(name="m", type="money"), "19.99 EUR")
    assert eur.value == {"amount": "19.99", "currency": "EUR"}
    assert coerce(FieldSpec(name="m", type="money"), "abc").ok is False
    assert coerce(FieldSpec(name="d", type="date"), "2026/11/06").value == "2026-11-06"
    assert coerce(FieldSpec(name="d", type="date"), "not a date").ok is False
    assert coerce(FieldSpec(name="b", type="boolean"), "off").value is False
    assert coerce(FieldSpec(name="u", type="url"), "mailto:a@b").ok is False
    enum = coerce(FieldSpec(name="e", type="enum", values=("active",)), "ACTIVE")
    assert enum.value == "active"
    array = coerce(FieldSpec(name="a", type="string[]", split="|"), "a|b")
    assert array.value == ["a", "b"]
    regex = coerce(
        FieldSpec(name="r", type="number", regex=r"(\d+)", regex_group=1),
        "x19",
    )
    assert regex.value == pytest.approx(19.0)
    assert coerce(FieldSpec(name="r", type="string", regex=r"(\d+)"), "x").ok is False
    assert coerce(FieldSpec(name="q", type="bogus"), "x").ok is False


def test_schema_validation_edges() -> None:
    with pytest.raises(PageHandError):
        parse_schema(None)
    root = parse_schema(
        {
            "kind": "table",
            "root": {"element_id": "el_1"},
            "fields": [{"name": "t", "selector": "td"}],
        }
    )
    assert root.root == '[data-pagehand-id="el_1"]'
    with pytest.raises(PageHandError):
        parse_schema(
            {
                "kind": "table",
                "root": {"selector": "t", "element_id": "e"},
                "fields": [{"name": "t", "selector": "td"}],
            }
        )
    with pytest.raises(PageHandError):
        parse_schema(
            {
                "kind": "table",
                "header": {"mode": "bogus"},
                "fields": [{"name": "t", "selector": "td"}],
            }
        )
    with pytest.raises(PageHandError) as limit:
        parse_schema(
            {
                "kind": "table",
                "options": {"max_rows": 20_000},
                "fields": [{"name": "t", "selector": "td"}],
            }
        )
    assert limit.value.code is ErrorCode.EXTRACT_LIMIT
    with pytest.raises(PageHandError):
        parse_schema(
            {
                "kind": "table",
                "options": {"max_cells": 0},
                "fields": [{"name": "t", "selector": "td"}],
            }
        )
    with pytest.raises(PageHandError):
        parse_schema(
            {
                "kind": "table",
                "options": {"dedupe_by": ["missing"]},
                "fields": [{"name": "t", "selector": "td"}],
            }
        )
    with pytest.raises(PageHandError):
        parse_schema({"kind": "table", "name": "1bad", "fields": [{"name": "t", "selector": "td"}]})
    with pytest.raises(PageHandError):
        parse_schema(
            {"kind": "table", "schema_version": "v1", "fields": [{"name": "t", "selector": "td"}]}
        )
    with pytest.raises(PageHandError):
        parse_schema(
            {
                "kind": "table",
                "fields": [{"name": "t", "selector": "td"}, {"name": "t", "selector": "td"}],
            }
        )
    with pytest.raises(PageHandError):
        parse_schema({"kind": "table", "fields": [{"name": "t", "selector": "td", "column": 0}]})
    with pytest.raises(PageHandError):
        parse_schema(
            {"kind": "table", "fields": [{"name": "t", "selector": "td", "from": "attribute"}]}
        )
    with pytest.raises(PageHandError):
        parse_schema(
            {"kind": "table", "fields": [{"name": "t", "selector": "td", "currency": "US"}]}
        )
    with pytest.raises(PageHandError):
        parse_schema({"kind": "table", "fields": [{"name": "t", "selector": "td", "type": "enum"}]})
    with pytest.raises(PageHandError):
        parse_schema({"kind": "table", "fields": [{"name": "t", "selector": "td", "bogus": 1}]})
    form = parse_schema({"kind": "form", "root": "form", "fields": [{"name": "email"}]})
    assert form.fields[0].selector == '[name="email"]'


def test_fit_result_bounds_and_cache_verification() -> None:
    result: dict[str, object] = {
        "rows": [{"v": "x" * 100} for _ in range(100)],
        "coverage": {"rows_returned": 100},
    }
    fitted = fit_result(result, 600)
    assert fitted["truncated"] is True
    rows = fitted["rows"]
    assert isinstance(rows, list) and len(rows) < 100
    with pytest.raises(PageHandError) as hard:
        fit_result({"rows": [{"v": "x" * 500}], "coverage": {}}, 20)
    assert hard.value.code is ErrorCode.EXTRACT_LIMIT

    index = ExtractionIndex()
    index.register(
        [
            IndexEntry(element_id="ex_row_1", selector="tr", frame_id="f0", revision="r1"),
            IndexEntry(element_id="ex_cell_1", selector="td", frame_id="f0", revision="r1"),
        ]
    )
    cached: dict[str, object] = {"rows": [{"element_id": "ex_row_1", "links": {"a": "ex_cell_1"}}]}
    assert verify_cached(cached, index, "r1") is True
    assert verify_cached(cached, index, "r2") is False
    assert verify_cached({"rows": "bad"}, index, "r1") is False


def test_index_missing_id_and_clear() -> None:
    index = ExtractionIndex(2)
    index.register(
        [
            IndexEntry(element_id=f"ex_{item}", selector="s", frame_id="f0", revision="r1")
            for item in range(3)
        ]
    )
    assert len(index) == 2
    with pytest.raises(PageHandError) as error:
        index.lookup("ex_0", revision="r1")
    assert error.value.code is ErrorCode.SNAPSHOT_STALE
    index.clear()
    assert len(index) == 0


def test_m2fix1_ambiguous_repetition_is_rejected_fast() -> None:
    """Catastrophic patterns fail at construction in well under 100 ms."""
    import time

    hostile = "(a|a?)+$"
    huge = "a" * 7_999 + "b"
    started = time.perf_counter()
    with pytest.raises(PageHandError) as error:
        SafeRegex(hostile).search(huge)
    assert error.value.code is ErrorCode.SCHEMA_INVALID
    assert time.perf_counter() - started < 0.1

    for pattern in ("(a+)+$", "(a|aa)+$", "((a+))+$", "(ab+)+"):
        with pytest.raises(PageHandError) as rejected:
            SafeRegex(pattern).search(huge)
        assert rejected.value.code is ErrorCode.SCHEMA_INVALID
    assert SafeRegex("(a|b)+").search("abab") == "abab"
    assert SafeRegex("(cat|dog)+").search("catdog") == "catdog"


def test_m2fix1_legitimate_patterns_still_work() -> None:
    """The safe subset keeps ordinary selectors/regexes usable."""
    assert SafeRegex(r"(\d{3})-(\d{4})", group=2).search("tel 555-1234") == "1234"
    assert SafeRegex(r"(foo|bar)").search("xx bar yy") == "bar"
    assert SafeRegex(r"([a-z]+)@([a-z]+)").search("mail me@example") == "me@example"
    assert SafeRegex("[a|b]+").search("xxa|b") == "a|b"
    assert SafeRegex(r"\(a\|b\)+").search("(a|b)") == "(a|b)"


def test_regex_validation_and_limits() -> None:
    for bad in ("", "a" * 513, r"(a)\1", "(a+)+", "("):
        with pytest.raises(PageHandError):
            SafeRegex.validate(bad)
    with pytest.raises(PageHandError):
        SafeRegex("(a)", group=2)
    with pytest.raises(PageHandError):
        SafeRegex("a", group=-1)
    with pytest.raises(PageHandError):
        SafeRegex("a").search(123)
    with pytest.raises(PageHandError) as limit:
        SafeRegex("a").find_all("aaa", limit=0)
    assert limit.value.code is ErrorCode.EXTRACT_LIMIT


def test_schema_record_summary_and_dict() -> None:
    record = SchemaRecord(
        name="prices",
        schema_hash="sha256:x",
        version=2,
        schema={"kind": "table", "fields": [{"name": "t"}]},
        saved_ms=5,
    )
    summary = record.summary()
    assert summary["fields"] == 1
    assert summary["saved_ms"] == 5
    assert record.to_dict()["schema"]["kind"] == "table"
