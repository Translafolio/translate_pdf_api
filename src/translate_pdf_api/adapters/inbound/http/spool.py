"""Disk space for PDFs on their way in or out."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from ....domain.errors import ApplicationError, ProblemCode

_RETRY_SECONDS = 10


class Spool:
    """Limit how many PDFs wait on disk at a time. Used from the event loop only."""

    def __init__(self, max_files: int, max_files_per_user: int) -> None:
        self._max_files = max_files
        self._max_files_per_user = max_files_per_user
        self._files: Counter[UUID] = Counter()

    @contextmanager
    def reserve(self, user_id: UUID) -> Iterator[None]:
        """Reserve the space of one PDF, or raise when there is none left."""
        if self._files[user_id] >= self._max_files_per_user:
            raise _busy("You have too many transfers at once; try again")
        if self._files.total() >= self._max_files:
            raise _busy("Too many transfers at once; try again")
        self._files[user_id] += 1
        try:
            yield
        finally:
            self._files[user_id] -= 1
            if not self._files[user_id]:
                del self._files[user_id]


def _busy(title: str) -> ApplicationError:
    return ApplicationError(
        ProblemCode.UNAVAILABLE, title, retry_after_seconds=_RETRY_SECONDS
    )
