"""Temporary files that don't outlive a process that was killed."""

import fcntl
import logging
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

_PREFIX = "translate-pdf-api-"


@contextmanager
def own_temporary_directory() -> Iterator[None]:
    """Keep all temporary files of this process in a directory of its own.

    The directory is locked while the process lives. Directories that nobody has
    locked were left behind by processes that were killed, so they are removed first.
    """
    parent = tempfile.gettempdir()
    _remove_leftovers(Path(parent))
    directory, lock = _create(parent)
    tempfile.tempdir = directory
    try:
        yield
    finally:
        tempfile.tempdir = parent
        shutil.rmtree(directory, ignore_errors=True)
        os.close(lock)


def _create(parent: str) -> tuple[str, int]:
    while True:
        directory = tempfile.mkdtemp(prefix=_PREFIX, dir=parent)
        lock = _lock(directory)
        if lock is not None:
            return directory, lock
        # Another process that starts right now took it for a leftover.


def _remove_leftovers(parent: Path) -> None:
    removed = 0
    for directory in parent.glob(f"{_PREFIX}*"):
        lock = _lock(directory)
        if lock is None:
            continue
        try:
            shutil.rmtree(directory, ignore_errors=True)
            removed += 1
        finally:
            os.close(lock)
    if removed:
        logger.info("Removed temporary files of stopped processes count: %s", removed)


def _lock(directory: str | Path) -> int | None:
    """Lock a directory of this user, or return None if that isn't possible."""
    try:
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status = os.fstat(descriptor)
        # It can be removed between the two calls above.
        if status.st_uid == os.geteuid() and status.st_nlink > 0:
            return descriptor
    except OSError:
        pass
    os.close(descriptor)
    return None
