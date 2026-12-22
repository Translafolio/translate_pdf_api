"""Look for JavaScript in a PDF. Only for the child processes that check PDFs."""

import re
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Protocol, cast

JAVASCRIPT_PROBLEM = "PDFs with JavaScript are not accepted"

# An action that runs a script, or one that carries a script for another purpose.
_JAVASCRIPT = re.compile(r"/S/JavaScript\b|/JS[\s(<]")


class _Objects(Protocol):
    """What is used of PyMuPDF's document, which has no type hints."""

    def xref_length(self) -> int: ...

    def xref_object(self, xref: int, compressed: bool) -> str: ...

    def close(self) -> None: ...


def has_javascript(path: Path) -> bool:
    """Tell whether any object of the PDF holds JavaScript."""
    # Imported here, as the caller limits itself before it loads the PDF library.
    import pymupdf

    open_pdf = cast("Callable[[Path], _Objects]", pymupdf.open)
    with closing(open_pdf(path)) as document:
        # The compressed form has no optional spaces, and names are spelled out.
        return any(
            _JAVASCRIPT.search(document.xref_object(xref, True))
            for xref in range(1, document.xref_length())
        )
