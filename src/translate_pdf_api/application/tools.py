"""Tools that change PDFs without storing them."""

import asyncio
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO
from uuid import UUID
from weakref import WeakValueDictionary

from ..domain.errors import ApplicationError, FieldError, ProblemCode
from ..domain.tools import ToolRequest
from .ports import FileStore, PdfTools

# Tools that work at the same time, for all users.
_TOOL_SLOTS = 2


class Tools:
    """Make new files from the user's stored files and from those they send."""

    def __init__(self, files: FileStore, tools: PdfTools) -> None:
        self._files = files
        self._tools = tools
        self._slots = asyncio.Semaphore(_TOOL_SLOTS)
        # Each lasts for as long as a request of its user holds or awaits it.
        self._turns: WeakValueDictionary[UUID, asyncio.Lock] = WeakValueDictionary()

    async def run(
        self,
        user_id: UUID,
        request: ToolRequest,
        uploads: Sequence[Path],
        result: IO[bytes],
    ) -> None:
        """Run a tool and write the new file to `result`, or raise.

        `uploads` are the files that came with the request, in order. Canceling stops
        the tool. Users take turns with themselves before they wait for a slot, so that
        none can take all slots.
        """
        expected = request.inputs.count(None)
        if len(uploads) != expected:
            raise ApplicationError(
                ProblemCode.INVALID_REQUEST,
                "The request is invalid",
                errors=(
                    FieldError(
                        "files", f"These options need {expected}, not {len(uploads)}"
                    ),
                ),
            )
        # Before waiting, as it tells whether all files exist.
        originals = await asyncio.to_thread(self._open, user_id, request.inputs)
        turn = self._turns.setdefault(user_id, asyncio.Lock())
        async with turn, self._slots:
            with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
                copies: dict[UUID, Path] = {}
                for file_id, chunks in originals.items():
                    copies[file_id] = Path(directory) / f"{file_id}.pdf"
                    await _copy(chunks, copies[file_id])
                remaining = iter(uploads)
                sources = [
                    next(remaining) if file_id is None else copies[file_id]
                    for file_id in request.inputs
                ]
                await self._tools.run(request.tool, sources, result)

    def _open(
        self, user_id: UUID, inputs: Sequence[UUID | None]
    ) -> Mapping[UUID, Iterator[bytes]]:
        """Find each original once, also when it is used several times."""
        return {
            file_id: self._files.stream_content(user_id, file_id).chunks
            for file_id in dict.fromkeys(inputs)
            if file_id is not None
        }


async def _copy(chunks: Iterator[bytes], target: Path) -> None:
    """Write an original to a file.

    Each piece has a thread call of its own. A thread can't be canceled, and one for
    all pieces would go on writing after the request ended.
    """
    with target.open("wb") as output:
        while await asyncio.to_thread(_copy_piece, chunks, output):
            pass


def _copy_piece(chunks: Iterator[bytes], output: IO[bytes]) -> bool:
    chunk = next(chunks, None)
    if chunk is None:
        return False
    output.write(chunk)
    return True
