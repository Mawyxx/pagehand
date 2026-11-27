"""Whole-page signature script and mapping for the Playwright adapter.

Why: a revision must change when ANY observable page detail changes. Hashing a
hand-picked subset (name/aria-checked/value/text) hides href/alt/data-*/title/
class edits and open shadow-root content, which made the extraction cache stale.
The script therefore walks the whole DOM, every attribute and every open shadow
root, and mixes text nodes as well (M2-FIX3, A34/A39).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any

from pagehand.adapters.playwright.frames import FrameRegistry
from pagehand.adapters.playwright.primitives import frame_name, frame_url
from pagehand.domain.signature import PageSignature

SIGNATURE_SCRIPT = """
() => {
  let hash = 2166136261;
  const mix = (value) => {
    const text = String(value == null ? '' : value);
    for (let index = 0; index < text.length; index += 1) {
      hash = Math.imul(hash ^ text.charCodeAt(index), 16777619);
    }
    hash = Math.imul(hash ^ 0x1f, 16777619);
  };
  const walk = (root) => {
    const stack = [root];
    while (stack.length > 0) {
      const node = stack.pop();
      if (node.nodeType === 3) {
        mix('#text');
        mix(node.nodeValue);
      } else if (node.nodeType === 1) {
        mix(node.tagName);
        mix(node.namespaceURI || '');
        const names = [];
        const attributes = node.attributes;
        if (attributes) {
          for (let index = 0; index < attributes.length; index += 1) {
            names.push(attributes[index].name);
          }
        }
        names.sort();
        for (const name of names) {
          mix(name);
          mix(node.getAttribute(name));
        }
        if ('value' in node) {
          mix('value');
          mix(node.value);
        }
        if ('checked' in node) {
          mix('checked');
          mix(node.checked);
        }
        if ('selected' in node) {
          mix('selected');
          mix(node.selected);
        }
        if (node.shadowRoot) {
          mix('#shadow');
          stack.push(node.shadowRoot);
        }
      }
      const children = node.childNodes;
      if (children) {
        for (let index = children.length - 1; index >= 0; index -= 1) {
          stack.push(children[index]);
        }
      }
    }
  };
  walk(document);
  mix(document.title || '');
  mix(location.href);
  const text = document.documentElement ? (document.documentElement.textContent || '') : '';
  return {
    url: location.href,
    ready_state: document.readyState,
    element_count: document.querySelectorAll('*').length,
    text_length: text.length,
    content_digest: (hash >>> 0).toString(16),
  };
}
"""


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def combine_frame_digests(main: object, frames: list[dict[str, object]]) -> str:
    """Fold every child frame (same- and cross-origin) into one content digest.

    Why: the parent DOM does not contain iframe content. Without the child
    digest a mutation inside `f0.1` leaves the revision and the extraction cache
    stale (A34/A39).
    """
    data = main if isinstance(main, dict) else {}
    payload = {
        "main": str(data.get("content_digest", "")),
        "url": str(data.get("url", "")),
        "frames": frames,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


async def frame_signature_parts(frames: FrameRegistry) -> list[dict[str, object]]:
    parts: list[dict[str, object]] = []
    for frame_id, frame in frames.entries().items():
        if frame_id == "f0":
            continue
        part: dict[str, object] = {
            "id": frame_id,
            "url": frame_url(frame),
            "name": frame_name(frame),
        }
        try:
            frame_raw = await frame.evaluate(SIGNATURE_SCRIPT)
        except Exception:
            # An unavailable frame is still part of page identity; the marker
            # changes the digest when it appears or disappears.
            part["status"] = "unavailable"
        else:
            data = frame_raw if isinstance(frame_raw, dict) else {}
            part["status"] = "ok"
            part["digest"] = str(data.get("content_digest", ""))
            part["url"] = str(data.get("url", part["url"]))
        parts.append(part)
    return parts


async def measure_signature(
    page: Any,
    frames: FrameRegistry,
    counters: SignatureCounters,
    *,
    url: str,
    navigation_epoch: int,
) -> PageSignature:
    """One full-page measurement: main DOM + every child frame digest."""
    raw = await page.evaluate(SIGNATURE_SCRIPT)
    parts = await frame_signature_parts(frames)
    signature = build_page_signature(
        raw,
        url=url,
        console_errors=counters.errors,
        console_warnings=counters.warnings,
        page_errors=counters.page_errors,
        navigation_epoch=navigation_epoch,
    )
    return replace(signature, content_digest=combine_frame_digests(raw, parts))


def build_page_signature(
    raw: object,
    *,
    url: str,
    console_errors: int,
    console_warnings: int,
    page_errors: int,
    navigation_epoch: int,
) -> PageSignature:
    data = raw if isinstance(raw, dict) else {}
    return PageSignature(
        url=str(data.get("url", url)),
        ready_state=str(data.get("ready_state", "complete")),
        element_count=_int(data.get("element_count")),
        text_length=_int(data.get("text_length")),
        console_errors=console_errors,
        console_warnings=console_warnings,
        page_errors=page_errors,
        navigation_epoch=navigation_epoch,
        content_digest=str(data.get("content_digest", "")),
    )


class SignatureCounters:
    """Console/page-error counters fed by Playwright listeners (metadata only)."""

    def __init__(self) -> None:
        self.errors = 0
        self.warnings = 0
        self.page_errors = 0

    def on_console(self, message: object) -> None:
        kind = str(getattr(message, "type", "") or "")
        if kind == "error":
            self.errors += 1
        elif kind == "warning":
            self.warnings += 1

    def on_page_error(self, error: object) -> None:
        self.page_errors += 1
