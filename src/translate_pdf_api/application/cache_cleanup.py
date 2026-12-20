"""Deletion of cached results that nobody uses any more."""

import asyncio
import logging

from ..domain.errors import ApplicationError
from ..domain.run import UNUSED_RESULT_LIFETIME
from .ports import ResultCleaner

logger = logging.getLogger(__name__)

_SWEEP_SECONDS = 24 * 60 * 60
_RETRY_SECONDS = 60 * 60


class CacheCleanup:
    """Delete unused results once a day.

    Several processes may do this at once: a second deletion finds nothing left.
    """

    def __init__(self, results: ResultCleaner) -> None:
        self._results = results

    async def run(self) -> None:
        """Delete unused results for as long as the process lives."""
        while True:
            done = await self._sweep()
            await asyncio.sleep(_SWEEP_SECONDS if done else _RETRY_SECONDS)

    async def _sweep(self) -> bool:
        """Delete once, and tell whether that worked."""
        try:
            deleted = await asyncio.to_thread(
                self._results.delete_unused, UNUSED_RESULT_LIFETIME
            )
        except ApplicationError:
            # The database is unavailable. What is due now is still due later.
            return False
        if deleted:
            logger.info("Deleted unused cached documents count: %s", deleted)
        return True
