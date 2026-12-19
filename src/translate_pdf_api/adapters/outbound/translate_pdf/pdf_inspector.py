"""Safe checks of uploaded PDFs."""

import asyncio
import json
import logging
import sys
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory

from ....domain.errors import ApplicationError, ProblemCode
from .messages import InspectionJson

logger = logging.getLogger(__name__)

_MODULE = "translate_pdf_api.adapters.outbound.translate_pdf.inspect_process"
_TIMEOUT_SECONDS = 90


class ProcessPdfInspector:
    """Parse each PDF in a process that has limits and no secrets."""

    def __init__(self, tool_environment: Mapping[str, str]) -> None:
        self._environment = dict(tool_environment)

    async def count_pages(self, content: bytes) -> int:
        """Return the page count, or raise when the PDF is unusable."""
        with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
            path = Path(directory) / "upload.pdf"
            await asyncio.to_thread(path.write_bytes, content)
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-m",
                _MODULE,
                str(path),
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


def _invalid(title: str) -> ApplicationError:
    return ApplicationError(ProblemCode.INVALID_PDF, title)
