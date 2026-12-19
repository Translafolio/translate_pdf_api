"""Signs of life, cancellation and release of runs."""

import asyncio
import unittest
from collections.abc import AsyncGenerator
from datetime import timedelta
from unittest.mock import Mock, patch
from uuid import UUID, uuid7

from translate_pdf_api.application import execution
from translate_pdf_api.application.execution import RunExecutor
from translate_pdf_api.application.ports import (
    Claim,
    ExecutionStore,
    ModelAccess,
    RunLost,
    TranslationFinished,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.llm import LlmSettings, LlmStep, LlmStepSettings
from translate_pdf_api.domain.run import EventDetails, RunOptions

_UNAVAILABLE = ApplicationError(ProblemCode.UNAVAILABLE, "Try again later")


class FakeTranslator:
    """Translate for a while, and remember whether it was stopped."""

    def __init__(self, seconds: float) -> None:
        self._seconds = seconds
        self.stopped = False

    async def translate(
        self,
        user_id: UUID,
        content: bytes,
        options: RunOptions,
        models: dict[LlmStep, ModelAccess],
    ) -> AsyncGenerator[EventDetails | TranslationFinished]:
        """Finish after the given time."""
        try:
            await asyncio.sleep(self._seconds)
        except asyncio.CancelledError:
            self.stopped = True
            raise
        yield TranslationFinished(b"key", None, False)


def _claim() -> Claim:
    llm = LlmSettings(LlmStepSettings(uuid7(), "model"))
    options = RunOptions("eng", "es-MX")
    return Claim(uuid7(), 1, uuid7(), uuid7(), options, llm)


class RunExecutorTest(unittest.IsolatedAsyncioTestCase):
    """The executor with a heartbeat every few milliseconds."""

    def setUp(self) -> None:
        """Replace everything outside the process."""
        self.runs = Mock(spec=ExecutionStore)
        self.runs.heartbeat.return_value = False
        self.claim = _claim()
        interval = patch.object(
            execution, "HEARTBEAT_INTERVAL", timedelta(milliseconds=5)
        )
        interval.start()
        self.addCleanup(interval.stop)

    def _executor(self, translator: FakeTranslator) -> RunExecutor:
        executor = RunExecutor(
            self.runs, Mock(), Mock(), Mock(), Mock(), translator, Mock()
        )
        access = patch.object(executor, "_model_access", return_value={})
        access.start()
        self.addCleanup(access.stop)
        return executor

    async def test_shows_signs_of_life_until_the_run_ends(self) -> None:
        """The run completes, and no heartbeat follows."""
        await self._executor(FakeTranslator(0.1)).execute(self.claim)

        self.runs.complete.assert_called_once()
        beats = self.runs.heartbeat.call_count
        self.assertGreater(beats, 1)
        await asyncio.sleep(0.03)
        self.assertEqual(self.runs.heartbeat.call_count, beats)

    async def test_heartbeat_notices_a_cancellation(self) -> None:
        """A cancellation works even when its message was lost."""
        self.runs.heartbeat.return_value = True
        translator = FakeTranslator(30)

        await self._executor(translator).execute(self.claim)

        self.assertTrue(translator.stopped)
        self.runs.cancel.assert_called_once_with(self.claim)
        self.runs.complete.assert_not_called()

    async def test_stops_when_another_worker_has_the_run(self) -> None:
        """A run that was taken over is left alone."""
        self.runs.heartbeat.side_effect = RunLost
        translator = FakeTranslator(30)

        await self._executor(translator).execute(self.claim)

        self.assertTrue(translator.stopped)
        self.runs.fail.assert_not_called()
        self.runs.cancel.assert_not_called()

    async def test_goes_on_when_a_heartbeat_fails(self) -> None:
        """A short outage of the database doesn't end the run."""
        self.runs.heartbeat.side_effect = _UNAVAILABLE

        await self._executor(FakeTranslator(0.05)).execute(self.claim)

        self.runs.complete.assert_called_once()

    async def test_release_survives_a_lost_run_and_a_lost_database(self) -> None:
        """A stopping worker never fails because of its run."""
        for error in (None, RunLost(), _UNAVAILABLE):
            with self.subTest(error=error):
                self.runs.release.side_effect = error
                await self._executor(FakeTranslator(0)).release(self.claim)
                self.runs.release.assert_called_with(self.claim)
