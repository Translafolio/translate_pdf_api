"""The daily deletion of unused results."""

import asyncio
import unittest
from unittest.mock import Mock, patch

from translate_pdf_api.application import cache_cleanup
from translate_pdf_api.application.cache_cleanup import CacheCleanup
from translate_pdf_api.application.ports import ResultCleaner
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.run import UNUSED_RESULT_LIFETIME

_LOGGER = "translate_pdf_api.application.cache_cleanup"


class CacheCleanupTest(unittest.IsolatedAsyncioTestCase):
    """Retries come after milliseconds, the next day never comes."""

    async def _clean(self, *outcomes: int | ApplicationError) -> Mock:
        """Run until every outcome was returned, then a little longer, then stop."""
        results = Mock(spec=ResultCleaner)
        results.delete_unused.side_effect = list(outcomes)
        with (
            patch.object(cache_cleanup, "_SWEEP_SECONDS", 1000),
            patch.object(cache_cleanup, "_RETRY_SECONDS", 0.001),
        ):
            task = asyncio.create_task(CacheCleanup(results).run())
            while results.delete_unused.call_count < len(outcomes):
                await asyncio.sleep(0.001)
            await asyncio.sleep(0.05)
            task.cancel()
            await asyncio.wait({task})
        return results

    async def test_deletes_results_unused_for_their_lifetime(self) -> None:
        """Once, then not again until the next day, and the count is logged."""
        with self.assertLogs(_LOGGER, "INFO") as logs:
            results = await self._clean(3)

        results.delete_unused.assert_called_once_with(UNUSED_RESULT_LIFETIME)
        self.assertEqual(
            logs.output, [f"INFO:{_LOGGER}:Deleted unused cached documents count: 3"]
        )

    async def test_logs_nothing_when_nothing_was_deleted(self) -> None:
        """A quiet day leaves no line."""
        with self.assertNoLogs(_LOGGER):
            results = await self._clean(0)

        results.delete_unused.assert_called_once()

    async def test_retries_soon_after_the_database_was_unavailable(self) -> None:
        """A failed deletion is tried again within the hour, not the next day."""
        error = ApplicationError(ProblemCode.UNAVAILABLE, "Try again later")

        results = await self._clean(error, error, 1)

        self.assertEqual(results.delete_unused.call_count, 3)
