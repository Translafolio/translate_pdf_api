"""Small PDFs, made with the library that the app reads them with."""

from collections.abc import Callable
from pathlib import Path
from typing import Protocol, Self, cast

import pymupdf


class Page(Protocol):
    """The part of a page that the tests write to."""

    def insert_text(self, point: tuple[int, int], text: str) -> int:
        """Write text at a point."""


class Document(Protocol):
    """The part of an untyped PyMuPDF document that the tests use."""

    def __enter__(self) -> Self:
        """Open."""

    def __exit__(self, *exc_info: object) -> None:
        """Close."""

    def new_page(self) -> Page:
        """Add a blank page."""

    def pdf_catalog(self) -> int:
        """Return the number of the catalog object."""

    def get_new_xref(self) -> int:
        """Reserve an object number."""

    def update_object(self, xref: int, value: str) -> None:
        """Set an object's source."""

    def xref_set_key(self, xref: int, key: str, value: str) -> None:
        """Set one key of an object."""

    def set_metadata(self, metadata: dict[str, str]) -> None:
        """Set the title and the like."""

    def save(self, path: Path) -> None:
        """Write the PDF."""


new_document = cast("Callable[[], Document]", pymupdf.open)


def write_pdf(path: Path, *, pages: int = 1, script: str | None = None) -> Path:
    """Write blank pages, and a JavaScript action when a script is given."""
    with new_document() as document:
        for _ in range(pages):
            document.new_page()
        if script is not None:
            document.xref_set_key(
                document.pdf_catalog(),
                "OpenAction",
                f"<</S/JavaScript/JS({script})>>",
            )
        document.save(path)
    return path
