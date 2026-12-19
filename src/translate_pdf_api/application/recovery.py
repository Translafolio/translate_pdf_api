"""Recovery of runs that were left behind."""

import asyncio
import logging

from ..domain.errors import ApplicationError
from ..domain.run import RESEND_JOB_AFTER, WORKER_LOST_AFTER
from .ports import Messenger, RecoveryStore

logger = logging.getLogger(__name__)

_SWEEP_SECONDS = 30


class RunRecovery:
    """Find runs whose worker or job was lost, and get them going again.

    Several processes may do this at once, because the store hands each run to one.
    """

    def __init__(self, runs: RecoveryStore, messenger: Messenger) -> None:
        self._runs = runs
        self._messenger = messenger

    async def run(self) -> None:
        """Look for lost runs for as long as the process lives."""
        while True:
            await self._sweep()
            await asyncio.sleep(_SWEEP_SECONDS)

    async def _sweep(self) -> None:
        try:
            found = await asyncio.to_thread(
                self._runs.recover, WORKER_LOST_AFTER, RESEND_JOB_AFTER
            )
        except ApplicationError:
            # The database is unavailable. The next sweep finds the same runs.
            return
        if found.runs:
            logger.warning("Recovered runs of lost workers count: %s", found.runs)
        if found.jobs:
            logger.info("Sending waiting jobs again count: %s", found.jobs)
        if found.runs or found.jobs:
            self._messenger.events_saved()
