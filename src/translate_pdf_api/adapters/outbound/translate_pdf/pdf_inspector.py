"""Safe checks of uploaded PDFs."""

import asyncio
import json
import logging
import sys
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory

from ....domain.errors import ApplicationError, ProblemCode
from ....domain.file import MAX_THUMBNAIL_BYTES
from .messages import InspectionJson

logger = logging.getLogger(__name__)

_MODULE = "translate_pdf_api.adapters.outbound.translate_pdf.inspect_process"
_THUMBNAIL_MODULE = "translate_pdf_api.adapters.outbound.translate_pdf.thumbnail_process"
_TIMEOUT_SECONDS = 90


class ProcessPdfInspector:
    """Parse each PDF in a process that has limits and no secrets."""

    def __init__(self, tool_environment: Mapping[str, str]) -> None:
        self._environment = dict(tool_environment)

    async def count_pages(self, content: Path) -> int:
        """Return the page count, or raise when the PDF is unusable."""
        with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-m",
                _MODULE,
                str(content),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=self._environment,
                cwd=directory,
            )
            try:
                async with asyncio.timeout(_TIMEOUT_SECONDS):
                    output, _ = await process.communicate()
            except TimeoutError:
                raise _invalid("The PDF takes too long to read") from None
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
        if process.returncode != 0:
            logger.warning("PDF check failed exit_code: %s", process.returncode)
            raise _invalid("The PDF could not be read safely")
        found: InspectionJson = json.loads(output)
        if found["page_count"] is None:
            raise _invalid(found["problem"] or "The PDF is invalid")
        return found["page_count"]

    async def draw_thumbnail(self, content: Path) -> bytes | None:
        """Draw the first page in a limited process, or return None when it fails."""
        with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-m",
                _THUMBNAIL_MODULE,
                str(content),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=self._environment,
                cwd=directory,
            )
            try:
                async with asyncio.timeout(_TIMEOUT_SECONDS):
                    image, _ = await process.communicate()
            except TimeoutError:
                logger.warning("Thumbnail took too long")
                return None
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
        if process.returncode != 0 or not 0 < len(image) <= MAX_THUMBNAIL_BYTES:
            logger.warning("Thumbnail failed exit_code: %s", process.returncode)
            return None
        return image


def _invalid(title: str) -> ApplicationError:
    return ApplicationError(ProblemCode.INVALID_PDF, title)
