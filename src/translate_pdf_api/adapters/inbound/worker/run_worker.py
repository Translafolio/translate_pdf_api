"""Loop that receives runs and executes them one by one."""

import asyncio
import logging
from uuid import UUID

from ....application.execution import RunExecutor
from ....application.ports import AnyClaim, JobQueue
from ....domain.errors import ApplicationError

logger = logging.getLogger(__name__)

_RETRY_SECONDS = 5


class RunWorker:
    """Execute one run at a time. A job is confirmed only when its run has ended."""

    def __init__(self, jobs: JobQueue, executor: RunExecutor) -> None:
        self._jobs = jobs
        self._executor = executor
        self._active: tuple[UUID, asyncio.Task[None]] | None = None

    async def run(self) -> None:
        """Execute runs for as long as the process lives."""
        await self._jobs.consume(self._process, self._cancel)

    async def _process(self, run_id: UUID) -> bool:
        """Execute a run, and tell whether its job is done."""
        try:
            claim = await self._executor.claim(run_id)
            if claim is not None:
                await self._execute(claim)
        except ApplicationError:
            logger.warning("Run postponed run_id: %s", run_id)
            await asyncio.sleep(_RETRY_SECONDS)
            return False
        return True

    async def _execute(self, claim: AnyClaim) -> None:
        """Run until the end or a cancellation.

        A run also goes on while the job queue is unavailable. Other workers leave it
        alone for as long as this one shows signs of life.
        """
        task = asyncio.create_task(self._executor.execute(claim))
        self._active = (claim.run_id, task)
        try:
            await asyncio.wait({task})
        finally:
            self._active = None
            if not task.done():
                # The worker is stopping, so another one can have the run.
                task.cancel()
                await asyncio.wait({task})
                await self._executor.release(claim)
        if task.cancelled():
            await self._executor.cancel(claim)
        else:
            task.result()

    def _cancel(self, run_id: UUID) -> None:
        if self._active is not None and self._active[0] == run_id:
            self._active[1].cancel()
