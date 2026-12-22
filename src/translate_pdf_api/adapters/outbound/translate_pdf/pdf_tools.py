"""Safe changes of PDFs and pictures that users send."""

import asyncio
import json
import logging
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO

from ....domain.errors import ApplicationError, ProblemCode
from ....domain.tools import (
    ArrangePdf,
    CompressPdf,
    ImagesToPdf,
    MergePdfs,
    PageOrientation,
    PdfTool,
    RotatePdf,
    SplitPdf,
)
from .tool_messages import ToolJobJson, ToolJson, ToolOutcomeJson

logger = logging.getLogger(__name__)

_MODULE = "translate_pdf_api.adapters.outbound.translate_pdf.tool_process"
_TIMEOUT_SECONDS = 300


class ProcessPdfTools:
    """Run each tool in a process that has limits and no secrets."""

    def __init__(self, tool_environment: Mapping[str, str]) -> None:
        self._environment = dict(tool_environment)

    async def run(
        self, tool: PdfTool, sources: Sequence[Path], result: IO[bytes]
    ) -> None:
        """Write the new file to `result`, or raise when there is none."""
        job: ToolJobJson = {
            "tool": _describe(tool),
            "sources": [str(source) for source in sources],
            "result": result.fileno(),
        }
        unusable = (
            ProblemCode.INVALID_IMAGE
            if isinstance(tool, ImagesToPdf)
            else ProblemCode.INVALID_PDF
        )
        with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-m",
                _MODULE,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=self._environment | {"HOME": directory, "TMPDIR": directory},
                cwd=directory,
                pass_fds=(result.fileno(),),
            )
            try:
                async with asyncio.timeout(_TIMEOUT_SECONDS):
                    output, _ = await process.communicate(json.dumps(job).encode())
            except TimeoutError:
                logger.warning("PDF tool took too long")
                raise ApplicationError(
                    unusable, "The files take too long to process"
                ) from None
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
        if process.returncode != 0:
            logger.warning("PDF tool failed exit_code: %s", process.returncode)
            raise ApplicationError(unusable, "The files could not be processed safely")
        outcome: ToolOutcomeJson = json.loads(output)
        problem = outcome["problem"]
        if problem is not None:
            raise ApplicationError(ProblemCode(problem["code"]), problem["title"])


def _describe(tool: PdfTool) -> ToolJson:
    match tool:
        case MergePdfs():
            return {"name": "merge"}
        case SplitPdf(ranges):
            return {
                "name": "split",
                "ranges": [(item.first, item.last) for item in ranges],
            }
        case CompressPdf(level):
            return {"name": "compress", "level": level.value}
        case RotatePdf(quarter_turns, pages):
            return {
                "name": "rotate",
                "quarter_turns": quarter_turns,
                "pages": None if pages is None else list(pages),
            }
        case ArrangePdf(pages):
            return {"name": "arrange", "pages": list(pages)}
    return {
        "name": "images",
        "page_size": tool.page_size.value,
        "landscape": tool.orientation is PageOrientation.LANDSCAPE,
        "margin": tool.margin.value,
        "quarter_turns": list(tool.quarter_turns),
    }
