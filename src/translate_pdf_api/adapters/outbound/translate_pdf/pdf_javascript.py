"""Look for JavaScript in a PDF. Only for the child processes that check PDFs."""

import re
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Protocol, cast

JAVASCRIPT_PROBLEM = "PDFs with JavaScript are not accepted"

# An action that runs a script, or one that carries a script for another purpose.
_JAVASCRIPT = re.compile(r"/S/JavaScript\b|/JS[\s(<]")
_REFERENCE = re.compile(r"\b(\d+) \d+ R\b")


class _Objects(Protocol):
    """What is used of PyMuPDF's document, which has no type hints."""

    def xref_length(self) -> int: ...

    def xref_object(self, xref: int, compressed: bool) -> str: ...

    def get_outline_xrefs(self) -> list[int]: ...

    def xref_get_key(self, xref: int, key: str) -> tuple[str, str]: ...

    def pdf_trailer(self) -> str: ...

    def close(self) -> None: ...


def has_javascript(path: Path) -> bool:
    """Tell whether any object of the PDF holds JavaScript."""
    # Imported here, as the caller limits itself before it loads the PDF library.
    import pymupdf

    open_pdf = cast("Callable[[Path], _Objects]", pymupdf.open)
    with closing(open_pdf(path)) as document:
        # The compressed form has no optional spaces, and names are spelled out.
        missing: set[int] = set()
        for xref in range(1, document.xref_length()):
            try:
                source = document.xref_object(xref, True)
            except RuntimeError as error:
                if str(error) != f"code=7: cannot find object in xref ({xref} 0 R)":
                    raise
                missing.add(xref)
                continue
            if _JAVASCRIPT.search(source):
                return True
        if missing:
            _check_missing_references(document, missing)
        return False


def _check_missing_references(document: _Objects, missing: set[int]) -> None:
    """Only tolerate absent structure elements used exclusively by bookmarks."""
    from translate_pdf.shared.pdf.model.pdf_validation_error import PdfValidationError

    bookmarks: Counter[int] = Counter()
    for outline in set(document.get_outline_xrefs()):
        kind, value = document.xref_get_key(outline, "SE")
        if kind == "xref":
            bookmarks[int(value.split()[0])] += 1

    # Count references in MuPDF's normalized form, including the trailer. A
    # second use elsewhere (or an unexplained hole) must still fail closed.
    references = Counter(map(int, _REFERENCE.findall(document.pdf_trailer())))
    for xref in range(1, document.xref_length()):
        if xref not in missing:
            source = document.xref_object(xref, True)
            references.update(map(int, _REFERENCE.findall(source)))
    if any(not bookmarks[n] or references[n] != bookmarks[n] for n in missing):
        raise PdfValidationError("Input PDF has damaged document structure")
