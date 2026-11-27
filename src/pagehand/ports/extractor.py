"""Extractor port — returns raw page data; domain builds the model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pagehand.domain.model import (
    ConsoleSummary,
    Counts,
    Element,
    Form,
    FormDescriptor,
    Frame,
    PageError,
    TextModel,
)
from pagehand.ports.browser import PageHandle


@dataclass(frozen=True, slots=True)
class ExtractOptions:
    include_hidden: bool = False
    max_elements: int = 2_000
    max_chars: int = 100_000


@dataclass(frozen=True, slots=True)
class RawPage:
    url: str
    title: str
    http_status: int
    ready_state: str
    elements: tuple[Element, ...] = ()
    forms: tuple[Form, ...] = ()
    form_descriptors: tuple[FormDescriptor, ...] = ()
    text: TextModel = TextModel()
    frames: tuple[Frame, ...] = ()
    console: ConsoleSummary = ConsoleSummary()
    page_errors: tuple[PageError, ...] = ()
    counts: Counts = Counts()
    warnings: tuple[str, ...] = ()


class PageExtractor(Protocol):
    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage: ...
