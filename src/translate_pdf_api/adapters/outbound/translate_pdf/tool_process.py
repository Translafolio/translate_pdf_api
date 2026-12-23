"""Process that uses one tool on PDFs or pictures and writes the new file.

It treats every source as hostile, so it limits itself before loading the PDF library.
"""

import json
import os
import resource
import shutil
import signal
import sys
from collections.abc import Sequence
from pathlib import Path
from zipfile import ZipFile

from ....domain.errors import ProblemCode
from ....domain.tools import MAX_RESULT_BYTES
from .pdf_javascript import JAVASCRIPT_PROBLEM, has_javascript
from .sandbox import isolate
from .tool_messages import ImagesJson, ToolJobJson, ToolJson, ToolOutcomeJson

_MIB = 1024 * 1024
_LIMITS = (
    (resource.RLIMIT_AS, 2048 * _MIB),
    (resource.RLIMIT_CPU, 300),
    (resource.RLIMIT_CORE, 0),
    (resource.RLIMIT_FSIZE, MAX_RESULT_BYTES),
    (resource.RLIMIT_NOFILE, 64),
)
# All in the working directory, which the server removes.
_PDF = Path("result.pdf")
_ZIP = Path("result.zip")
_PARTS = Path("parts")


class SizeLimit:
    """Notices the signal of a write past the limit.

    The PDF library reports the failed write like any other error.
    """

    def __init__(self) -> None:
        self.is_exceeded = False

    def on_signal(self, _number: int, _frame: object) -> None:
        """Remember it. The write itself fails and ends the work."""
        self.is_exceeded = True


def main() -> None:
    """Read a ToolJobJson, write the new file and answer with a ToolOutcomeJson."""
    # It comes from the server, and says which files this process may read.
    job: ToolJobJson = json.loads(sys.stdin.buffer.read())
    isolate(network=False, readable=map(Path, job["sources"]))
    size_limit = SizeLimit()
    signal.signal(signal.SIGXFSZ, size_limit.on_signal)
    for limit, value in _LIMITS:
        resource.setrlimit(limit, (value, value))
    # The PDF library may print to standard output, so the answer gets a private copy.
    output = os.dup(1)
    os.dup2(2, 1)
    os.write(output, json.dumps(_run(job, size_limit)).encode("utf-8"))


def _run(job: ToolJobJson, size_limit: SizeLimit) -> ToolOutcomeJson:
    # Only these modules, as the whole SDK takes seconds to load.
    from translate_pdf.shared.pdf.model.image_validation_error import (
        ImageValidationError,
    )
    from translate_pdf.shared.pdf.model.page_range_error import PageRangeError
    from translate_pdf.shared.pdf.model.pdf_validation_error import PdfValidationError

    try:
        made = _use(job["tool"], [Path(source) for source in job["sources"]])
        with made.open("rb") as content, os.fdopen(job["result"], "wb") as result:
            shutil.copyfileobj(content, result)
    except (PdfValidationError, ImageValidationError, OSError) as error:
        if size_limit.is_exceeded:
            title = f"The new file would be larger than {MAX_RESULT_BYTES // _MIB} MiB"
            return _problem(ProblemCode.FILE_TOO_LARGE, title)
        # The messages are the SDK's own fixed ones, which never hold document data.
        if isinstance(error, PageRangeError):
            return _problem(ProblemCode.PAGE_OUT_OF_RANGE, str(error))
        if isinstance(error, PdfValidationError):
            return _problem(ProblemCode.INVALID_PDF, str(error))
        if isinstance(error, ImageValidationError):
            return _problem(ProblemCode.INVALID_IMAGE, str(error))
        raise
    return {"problem": None}


def _problem(code: ProblemCode, title: str) -> ToolOutcomeJson:
    return {"problem": {"code": code.value, "title": title}}


def _use(tool: ToolJson, sources: Sequence[Path]) -> Path:
    """Make the new file and return its path, or raise one of the SDK's errors."""
    if tool["name"] == "images":
        return _make_pages(tool, sources)
    from translate_pdf.shared.pdf.model.pdf_compression import PdfCompression
    from translate_pdf.shared.pdf.utils import page_tools

    # The same PDF can be joined several times.
    for source in dict.fromkeys(sources):
        _check(source)
    if tool["name"] == "merge":
        page_tools.merge_pdfs(sources, _PDF)
        return _PDF
    source = sources[0]
    if tool["name"] == "split":
        return _split(source, tool["ranges"])
    if tool["name"] == "compress":
        page_tools.compress_pdf(source, PdfCompression(tool["level"]), _PDF)
    elif tool["name"] == "rotate":
        page_tools.rotate_pdf(source, tool["quarter_turns"], tool["pages"], _PDF)
    else:
        page_tools.arrange_pdf(source, tool["pages"], _PDF)
    return _PDF


def _check(source: Path) -> None:
    """Refuse what an upload would be refused for."""
    from translate_pdf.shared.pdf.model.pdf_validation_error import PdfValidationError
    from translate_pdf.shared.pdf.utils.validation import validate_pdf

    validate_pdf(source)
    if has_javascript(source):
        raise PdfValidationError(JAVASCRIPT_PROBLEM)


def _split(source: Path, ranges: Sequence[tuple[int, int]]) -> Path:
    """Pack one PDF for each range.

    Each is removed once it is packed. A hundred ranges may all hold the whole PDF,
    and together they would fill the disk before the ZIP file reaches its limit.
    """
    from translate_pdf.shared.pdf.utils.page_tools import split_pdf

    _PARTS.mkdir()
    with ZipFile(_ZIP, "w") as archive:
        for number, (first, last) in enumerate(ranges, start=1):
            for part in split_pdf(source, [(first, last)], _PARTS):
                archive.write(part, f"{number:03}_pages-{first}-{last}.pdf")
                part.unlink()
    return _ZIP


def _make_pages(tool: ImagesJson, sources: Sequence[Path]) -> Path:
    from translate_pdf.shared.pdf.model.image_page_layout import (
        ImagePageLayout,
        PageMargin,
        PageSize,
    )
    from translate_pdf.shared.pdf.model.page_image import PageImage
    from translate_pdf.shared.pdf.utils.image_pages import images_to_pdf

    images = [
        PageImage(source, turns)
        for source, turns in zip(sources, tool["quarter_turns"], strict=True)
    ]
    layout = ImagePageLayout(
        page_size=PageSize(tool["page_size"]),
        landscape=tool["landscape"],
        margin=PageMargin(tool["margin"]),
    )
    images_to_pdf(images, layout, _PDF)
    return _PDF


if __name__ == "__main__":
    main()
