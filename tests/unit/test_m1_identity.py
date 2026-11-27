"""T-001…T-005 — M1 identity: anchor ladder, generated IDs, collisions, stability."""

from __future__ import annotations

from pagehand.domain.identity import (
    ElementDescriptor,
    element_id,
    is_generated_id,
    resolve_collisions,
    stability_for,
)


def test_anchor_ladder_is_deterministic() -> None:
    anchors = [
        ("id", "signup", "high"),
        ("testid", "register", "high"),
        ("name", "email", "high"),
        ("aria-label", "Sign in", "medium"),
        ("label", "Email", "medium"),
        ("href", "/terms", "medium"),
        ("placeholder", "Email", "medium"),
        ("text", "Continue", "medium"),
        ("path", "div > button", "low"),
    ]
    for kind, value, expected in anchors:
        desc = ElementDescriptor(tag="button", anchor_kind=kind, anchor_value=value)
        assert element_id(desc) == element_id(desc)
        assert stability_for(kind) == expected


def test_generated_ids_are_rejected_as_anchors() -> None:
    for value in (":r12:", "ember123", "deadbeefdeadbeef", "550e8400-e29b-41d4-a716-446655440000"):
        assert is_generated_id(value) is True
    assert is_generated_id("signup") is False


def test_collision_resolution_is_deterministic() -> None:
    assert resolve_collisions(["el_a", "el_a", "el_b"]) == ["el_a", "el_a#2", "el_b"]
    assert resolve_collisions(["el_a", "el_a"]) == ["el_a", "el_a#2"]


def test_same_anchor_same_id_different_anchor_different_id() -> None:
    first = ElementDescriptor(tag="button", anchor_kind="id", anchor_value="a")
    second = ElementDescriptor(tag="button", anchor_kind="id", anchor_value="b")
    assert element_id(first) != element_id(second)
