"""The loop that executes runs."""

import asyncio
import unittest
from unittest.mock import Mock, create_autospec, patch
from uuid import uuid7

from translate_pdf_api.adapters.inbound.worker import run_worker
from translate_pdf_api.adapters.inbound.worker.run_worker import RunWorker
from translate_pdf_api.application.execution import RunExecutor
from translate_pdf_api.application.ports import JobQueue
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode


class RunWorkerTest(unittest.IsolatedAsyncioTestCase):
    """One job at a time."""

    async def asyncSetUp(self) -> None:
        """Capture the callbacks that the worker gives the queue."""
        self.jobs = Mock(spec=JobQueue)
        self.executor: Mock = create_autospec(RunExecutor, instance=True)
        self.claim = Mock(run_id=uuid7())
        self.executor.claim.return_value = self.claim
        await RunWorker(self.jobs, self.executor).run()
        self.process, self.cancel = self.jobs.consume.call_args.args

    async def test_executes_a_run(self) -> None:
        """The job is done when the run is."""
        self.assertTrue(await self.process(self.claim.run_id))

        self.executor.claim.assert_awaited_once_with(self.claim.run_id)
        self.executor.execute.assert_awaited_once_with(self.claim)
        self.executor.cancel.assert_not_called()
        self.executor.release.assert_not_called()

    async def test_nothing_to_do(self) -> None:
        """A second copy of a job is confirmed."""
        self.executor.claim.return_value = None

        self.assertTrue(await self.process(uuid7()))

        self.executor.execute.assert_not_called()

    async def test_database_unavailable(self) -> None:
        """The job comes back later."""
        self.executor.claim.side_effect = ApplicationError(
            ProblemCode.UNAVAILABLE, "Later"
        )

        with (
            patch.object(run_worker, "_RETRY_SECONDS", 0),
            self.assertLogs(run_worker.logger, "WARNING"),
        ):
            self.assertFalse(await self.process(uuid7()))

    async def test_cancellation(self) -> None:
        """Only the active run is stopped, and then marked as canceled."""
        started = asyncio.Event()

        async def execute(_: object) -> None:
            started.set()
            await asyncio.sleep(30)

        self.executor.execute.side_effect = execute
        async with asyncio.timeout(5):
            job = asyncio.create_task(self.process(self.claim.run_id))
            await started.wait()
            self.cancel(uuid7())
            await asyncio.sleep(0)
            self.assertFalse(job.done())
            self.cancel(self.claim.run_id)

            self.assertTrue(await job)

        self.executor.cancel.assert_awaited_once_with(self.claim)
        self.executor.release.assert_not_called()
        self.cancel(self.claim.run_id)

    async def test_stopping_worker_gives_the_run_back(self) -> None:
        """The translation stops first."""
        started = asyncio.Event()

        async def execute(_: object) -> None:
            started.set()
            await asyncio.sleep(30)

        self.executor.execute.side_effect = execute
        async with asyncio.timeout(5):
            job = asyncio.create_task(self.process(self.claim.run_id))
            await started.wait()
            job.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await job

        self.executor.release.assert_awaited_once_with(self.claim)
        self.executor.cancel.assert_not_called()

    async def test_crash_of_the_executor(self) -> None:
        """An unexpected error is not swallowed."""
        self.executor.execute.side_effect = RuntimeError

        with self.assertRaises(RuntimeError):
            await self.process(self.claim.run_id)
