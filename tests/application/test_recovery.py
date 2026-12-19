"""The search for lost runs."""

import asyncio
import unittest
from unittest.mock import Mock, patch

from translate_pdf_api.application import recovery
from translate_pdf_api.application.ports import Messenger, Recovered, RecoveryStore
from translate_pdf_api.application.recovery import RunRecovery
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.run import RESEND_JOB_AFTER, WORKER_LOST_AFTER


class RunRecoveryTest(unittest.IsolatedAsyncioTestCase):
    """Sweeps every few milliseconds."""

    async def _sweep(self, *found: Recovered | ApplicationError) -> tuple[Mock, Mock]:
        """Run until every result was returned, then stop."""
        runs, messenger = Mock(spec=RecoveryStore), Mock(spec=Messenger)
        nothing = Recovered(0, 0)
        runs.recover.side_effect = [*found, *[nothing] * 1000]
        with patch.object(recovery, "_SWEEP_SECONDS", 0.001):
            task = asyncio.create_task(RunRecovery(runs, messenger).run())
            while runs.recover.call_count <= len(found):
                await asyncio.sleep(0.001)
            task.cancel()
            await asyncio.wait({task})
        return runs, messenger

    async def test_sends_events_only_when_something_was_found(self) -> None:
        """The messenger is woken up once for each useful sweep."""
        runs, messenger = await self._sweep(
            Recovered(1, 0), Recovered(0, 0), Recovered(0, 2)
        )

        runs.recover.assert_called_with(WORKER_LOST_AFTER, RESEND_JOB_AFTER)
        self.assertEqual(messenger.events_saved.call_count, 2)

    async def test_goes_on_after_the_database_was_unavailable(self) -> None:
        """One failed sweep doesn't end the search."""
        error = ApplicationError(ProblemCode.UNAVAILABLE, "Try again later")

        _, messenger = await self._sweep(error, Recovered(1, 0))

        messenger.events_saved.assert_called_once()
