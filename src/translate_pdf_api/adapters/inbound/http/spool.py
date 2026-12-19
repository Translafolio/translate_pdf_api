"""Disk space for PDFs on their way in or out."""

from collections.abc import Iterator
from contextlib import contextmanager

from ....domain.errors import ApplicationError, ProblemCode

_RETRY_SECONDS = 10


class Spool:
    """Limit how many PDFs wait on disk at a time. Used from the event loop only."""

    def __init__(self, max_files: int) -> None:
        self._free = max_files

    @contextmanager
    def reserve(self) -> Iterator[None]:
        """Reserve the space of one PDF, or raise when there is none left."""
        if self._free == 0:
            raise ApplicationError(
                ProblemCode.UNAVAILABLE,
                "Too many transfers at once; try again",
                retry_after_seconds=_RETRY_SECONDS,
            )
        self._free -= 1
        try:
            yield
        finally:
            self._free += 1
