"""Signs of life, cancellation and release of runs."""

import asyncio
import unittest
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock, call, patch
from uuid import UUID, uuid7

from translate_pdf_api.application import execution
from translate_pdf_api.application.execution import RunExecutor
from translate_pdf_api.application.ports import (
    Claim,
    EndpointPolicy,
    ExecutionStore,
    ExtractionClaim,
    ExtractionFinished,
    FileStore,
    KeyCipher,
    KeyUnreadable,
    LlmStore,
    Messenger,
    ModelAccess,
    RenderFinished,
    RenderInput,
    RenderJob,
    RunLost,
    TranslationFailed,
    TranslationFinished,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.llm import (
    EncryptedKey,
    LlmProvider,
    LlmSettings,
    LlmStep,
    LlmStepSettings,
    StoredCredential,
)
from translate_pdf_api.domain.run import (
    EventDetails,
    OcrEngine,
    RunError,
    RunErrorCause,
    RunEventType,
    RunOptions,
    RunStepName,
)
from translate_pdf_api.domain.text_block import BlockEdit
from translate_pdf_api.domain.text_extraction import (
    ExtractedPage,
    TextExtractionOptions,
)
from translate_pdf_api.domain.token_usage import (
    StepTokens,
    TokenCounts,
    TokenUsage,
)

from ..support import factories

_KEY = EncryptedKey(b"ciphertext", b"nonce", "1234")
_FINISHED = TranslationFinished(b"key", 7, True)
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


class ScriptedTranslator:
    """Report the given updates, and remember the models."""

    def __init__(
        self,
        *updates: EventDetails | TranslationFinished | RenderFinished,
        failure: Exception | None = None,
        seconds: float = 0,
    ) -> None:
        self._updates = updates
        self._failure = failure
        self._seconds = seconds
        self.models: dict[LlmStep, ModelAccess] = {}
        self.work: RenderInput | None = None

    async def translate(
        self,
        user_id: UUID,
        content: bytes,
        options: RunOptions,
        models: dict[LlmStep, ModelAccess],
    ) -> AsyncGenerator[EventDetails | TranslationFinished]:
        """Wait, then report or fail."""
        self.models = models
        await asyncio.sleep(self._seconds)
        for update in self._updates:
            if not isinstance(update, RenderFinished):
                yield update
        if self._failure is not None:
            raise self._failure

    async def render(
        self,
        user_id: UUID,
        content: bytes,
        options: RunOptions,
        models: dict[LlmStep, ModelAccess],
        work: RenderInput,
    ) -> AsyncGenerator[EventDetails | RenderFinished]:
        """Remember the work, then report or fail."""
        self.models, self.work = models, work
        for update in self._updates:
            if not isinstance(update, TranslationFinished):
                yield update
        if self._failure is not None:
            raise self._failure


class ExtractingTranslator:
    """Report the given updates of a text extraction, and remember the calls."""

    def __init__(
        self,
        *updates: EventDetails | ExtractionFinished,
        failure: Exception | None = None,
    ) -> None:
        self._updates = updates
        self._failure = failure
        self.calls: list[
            tuple[UUID, bytes, TextExtractionOptions, ModelAccess | None]
        ] = []

    async def extract_text(
        self,
        user_id: UUID,
        content: bytes,
        options: TextExtractionOptions,
        ocr_model: ModelAccess | None,
    ) -> AsyncGenerator[EventDetails | ExtractionFinished]:
        """Remember the call, then report or fail."""
        self.calls.append((user_id, content, options, ocr_model))
        for update in self._updates:
            yield update
        if self._failure is not None:
            raise self._failure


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


class OutcomeTestCase(unittest.IsolatedAsyncioTestCase):
    """An executor with everything outside replaced."""

    def setUp(self) -> None:
        """A claim with one model, and everything outside replaced."""
        self.runs = Mock(spec=ExecutionStore)
        self.runs.add_event.return_value = False
        self.files = Mock(spec=FileStore)
        self.llm = Mock(spec=LlmStore)
        self.cipher = Mock(spec=KeyCipher)
        self.endpoints = Mock(spec=EndpointPolicy)
        self.messenger = Mock(spec=Messenger)
        self.translator = ScriptedTranslator(_FINISHED)
        self.claim = _claim()
        self.endpoints.allows.return_value = True
        self.cipher.decrypt.return_value = "plain"
        self._credential(base_url="https://llm.example.com")

    def _credential(
        self,
        *,
        provider: LlmProvider = LlmProvider.OPENAI,
        base_url: str | None = None,
        verify_tls: bool = True,
        key: EncryptedKey | None = _KEY,
    ) -> None:
        credential_id = self.claim.llm.default.credential_id
        stored = StoredCredential(
            replace(
                factories.credential(provider=provider, base_url=base_url),
                id=credential_id,
                verify_tls=verify_tls,
            ),
            key,
        )
        self.llm.load_credentials.return_value = {credential_id: stored}

    def _executor(self) -> RunExecutor:
        return RunExecutor(
            self.runs,
            self.files,
            self.llm,
            self.cipher,
            self.endpoints,
            self.translator,
            self.messenger,
        )

    def _assert_failed(
        self, error: RunError, cause: RunErrorCause | None = None
    ) -> None:
        self.runs.fail.assert_called_once_with(self.claim, error, cause, None)
        self.runs.complete.assert_not_called()


class RunExecutorOutcomeTest(OutcomeTestCase):
    """How a run can end."""

    async def test_claim(self) -> None:
        """The claim of the store, whose new event is sent."""
        run_id = uuid7()

        result = await self._executor().claim(run_id)

        self.assertIs(result, self.runs.claim.return_value)
        self.runs.claim.assert_called_once_with(run_id)
        self.messenger.events_saved.assert_called_once_with()

    async def test_saves_events_and_completes(self) -> None:
        """Each update is saved before it is sent."""
        progress = EventDetails(RunEventType.STEP_STARTED, RunStepName.OCR)
        self.translator = ScriptedTranslator(progress, _FINISHED)

        await self._executor().execute(self.claim)

        self.runs.add_event.assert_called_once_with(self.claim, progress, ())
        self.runs.complete.assert_called_once_with(
            self.claim, b"key", 7, cache_hit=True
        )
        self.assertEqual(self.messenger.events_saved.call_count, 2)
        self.files.load_content.assert_called_once_with(
            self.claim.user_id, self.claim.file_id
        )

    async def test_token_usage(self) -> None:
        """Only what each event adds, for the model as the user wrote it."""
        default = replace(self.claim.llm.default, model="openai/main")
        ocr = replace(default, model="eyes")
        self.claim = replace(self.claim, llm=LlmSettings(default, ocr=ocr))
        self._credential()

        def event(
            step: RunStepName, llm_step: LlmStep, *counts: int
        ) -> EventDetails:
            tokens = StepTokens(llm_step, TokenCounts(*counts))
            return EventDetails(
                RunEventType.STEP_COMPLETED, step, tokens_so_far=(tokens,)
            )

        events = (
            event(RunStepName.OCR, LlmStep.OCR, 10, 5, 1, 0),
            event(RunStepName.OCR, LlmStep.OCR, 30, 5, 2, 1),
            event(RunStepName.OCR, LlmStep.OCR, 30, 5, 2, 1),
            # Reading and rendering can both ask the layout model.
            event(RunStepName.OCR, LlmStep.LAYOUT, 8, 8, 1, 0),
            event(RunStepName.RENDERING, LlmStep.LAYOUT, 7, 6, 5, 4),
        )
        self.translator = ScriptedTranslator(*events, _FINISHED)

        # A second attempt runs in a process of its own, which counts from zero.
        for _ in range(2):
            await self._executor().execute(self.claim)

        openai = LlmProvider.OPENAI
        usage = [
            (TokenUsage(LlmStep.OCR, openai, "eyes", TokenCounts(10, 5, 1, 0)),),
            (TokenUsage(LlmStep.OCR, openai, "eyes", TokenCounts(20, 0, 1, 1)),),
            (),
            (
                TokenUsage(
                    LlmStep.LAYOUT, openai, "openai/main", TokenCounts(8, 8, 1, 0)
                ),
            ),
            (
                TokenUsage(
                    LlmStep.LAYOUT, openai, "openai/main", TokenCounts(7, 6, 5, 4)
                ),
            ),
        ]
        self.assertEqual(
            self.runs.add_event.call_args_list,
            [
                call(self.claim, saved, used)
                for saved, used in zip(events, usage, strict=True)
            ]
            * 2,
        )

    async def test_models_of_every_step(self) -> None:
        """Keys are decrypted for this user and credential."""
        await self._executor().execute(self.claim)

        credential_id = self.claim.llm.default.credential_id
        access = ModelAccess(
            "openai/model",
            "https://llm.example.com",
            True,
            "plain",
            None,
            None,
            LlmProvider.OPENAI,
            "model",
        )
        self.assertEqual(self.translator.models, {step: access for step in LlmStep})
        self.cipher.decrypt.assert_called_once_with(
            _KEY, self.claim.user_id, credential_id
        )
        self.endpoints.allows.assert_called_once_with(
            "https://llm.example.com", verify_tls=True, provider=LlmProvider.OPENAI
        )

    async def test_ollama_without_a_key(self) -> None:
        """Its chat endpoint has a prefix of its own."""
        url = "http://ollama.example.com:11434"
        self._credential(
            provider=LlmProvider.OLLAMA, base_url=url, verify_tls=False, key=None
        )

        await self._executor().execute(self.claim)

        self.endpoints.allows.assert_called_once_with(url, verify_tls=False, provider=LlmProvider.OLLAMA)
        model = self.translator.models[LlmStep.OCR]
        self.assertEqual(
            (model.provider_model, model.api_key), ("ollama_chat/model", None)
        )
        self.cipher.decrypt.assert_not_called()

    async def test_model_saved_with_its_prefix(self) -> None:
        """The provider is named once, and other slashes belong to the model."""
        cases = (
            (LlmProvider.DEEPSEEK, "deepseek/deepseek-chat", "deepseek/deepseek-chat"),
            (LlmProvider.OLLAMA, "ollama/llama3", "ollama_chat/llama3"),
            (LlmProvider.OLLAMA, "ollama_chat/llama3", "ollama_chat/llama3"),
            (LlmProvider.OPENROUTER, "openai/gpt-4o", "openrouter/openai/gpt-4o"),
            (
                LlmProvider.OPENROUTER,
                "openrouter/openai/gpt-4o",
                "openrouter/openai/gpt-4o",
            ),
            (LlmProvider.OPENROUTER, "openrouter/auto", "openrouter/openrouter/auto"),
            (LlmProvider.GROQ, "groq/compound", "groq/groq/compound"),
            (LlmProvider.GROQ, "groq/llama-3.3", "groq/llama-3.3"),
            (LlmProvider.OPENAI, "openai-model", "openai/openai-model"),
            (LlmProvider.OPENAI, "openai/", "openai/openai/"),
        )
        for provider, model, expected in cases:
            with self.subTest(provider=provider, model=model):
                default = replace(self.claim.llm.default, model=model)
                self.claim = replace(self.claim, llm=LlmSettings(default))
                self._credential(provider=provider)

                await self._executor().execute(self.claim)

                self.assertEqual(
                    {access.provider_model for access in self.translator.models.values()},
                    {expected},
                )

    async def test_cancel_noticed_with_an_event(self) -> None:
        """The translation stops and the run is canceled."""
        self.runs.add_event.return_value = True
        self.translator = ScriptedTranslator(
            EventDetails(RunEventType.CACHE_HIT), _FINISHED
        )

        await self._executor().execute(self.claim)

        self.runs.cancel.assert_called_once_with(self.claim)
        self.runs.complete.assert_not_called()

    async def test_translation_without_a_result(self) -> None:
        """A translator that just stops is an error."""
        self.translator = ScriptedTranslator()

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.INTERNAL_ERROR)

    async def test_translation_failed(self) -> None:
        """The safe error of the translator."""
        self.translator = ScriptedTranslator(
            failure=TranslationFailed(RunError.OCR_FAILED)
        )

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.OCR_FAILED)

    async def test_translation_failed_because_of_the_provider(self) -> None:
        """What the provider answered is saved and logged with the error."""
        self.translator = ScriptedTranslator(
            failure=TranslationFailed(
                RunError.TRANSLATION_FAILED, RunErrorCause.RATE_LIMITED
            )
        )

        with self.assertLogs(execution.logger, "WARNING") as logs:
            await self._executor().execute(self.claim)

        self._assert_failed(RunError.TRANSLATION_FAILED, RunErrorCause.RATE_LIMITED)
        self.assertIn(
            "error: translation_failed cause: rate_limited", logs.records[0].getMessage()
        )
        self.messenger.events_saved.assert_called_once_with()

    async def test_crash(self) -> None:
        """Anything unexpected fails the run."""
        self.files.load_content.side_effect = RuntimeError("boom")

        with self.assertLogs(execution.logger, "ERROR"):
            await self._executor().execute(self.claim)

        self._assert_failed(RunError.INTERNAL_ERROR)

    async def test_time_limit(self) -> None:
        """A run that takes too long times out."""
        self.translator = ScriptedTranslator(seconds=30)

        with patch.object(execution, "RUN_TIME_LIMIT", timedelta(milliseconds=20)):
            await self._executor().execute(self.claim)

        self._assert_failed(RunError.TIMED_OUT)

    async def test_database_unavailable(self) -> None:
        """The caller has to try again later."""
        self.files.load_content.side_effect = _UNAVAILABLE

        with self.assertRaises(ApplicationError):
            await self._executor().execute(self.claim)

        self.runs.fail.assert_not_called()

    async def test_run_taken_over(self) -> None:
        """A lost run is neither failed nor canceled."""
        self.runs.complete.side_effect = RunLost

        await self._executor().execute(self.claim)

        self.runs.fail.assert_not_called()

    async def test_lost_while_failing_or_canceling(self) -> None:
        """Both are only logged."""
        self.runs.fail.side_effect = RunLost
        self.runs.cancel.side_effect = RunLost
        self.translator = ScriptedTranslator()

        with self.assertLogs(execution.logger, "WARNING"):
            await self._executor().execute(self.claim)
            await self._executor().cancel(self.claim)

    async def test_unavailable_credential(self) -> None:
        """A deleted credential ends the run."""
        self.llm.load_credentials.return_value = {}

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.CREDENTIAL_UNAVAILABLE)
        self.cipher.decrypt.assert_not_called()

    async def test_endpoint_no_longer_allowed(self) -> None:
        """Checked again before the key is decrypted."""
        self.endpoints.allows.return_value = False

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.ENDPOINT_NOT_ALLOWED)
        self.cipher.decrypt.assert_not_called()

    async def test_unreadable_key(self) -> None:
        """Another encryption key can't open it."""
        self.cipher.decrypt.side_effect = KeyUnreadable

        with self.assertLogs(execution.logger, "ERROR"):
            await self._executor().execute(self.claim)

        self._assert_failed(RunError.CREDENTIAL_UNAVAILABLE)


class RenderOutcomeTest(OutcomeTestCase):
    """How rendering a completed run's pages again can end."""

    def setUp(self) -> None:
        """A claim to render page 2 with one edit."""
        super().setUp()
        self.claim = replace(self.claim, render=RenderJob(b"key", (2,)))
        self._credential(base_url="https://llm.example.com")
        self.block_id = uuid7()
        self.runs.load_render_input.return_value = (
            {self.block_id: BlockEdit("mine")},
            b"%PDF-old",
        )
        self.files.load_content.return_value = b"%PDF-source"

    async def test_saves_events_and_completes(self) -> None:
        """The edits and the PDF before go to the translator; the new PDF is kept."""
        progress = EventDetails(RunEventType.STEP_STARTED, RunStepName.RENDERING)
        self.translator = ScriptedTranslator(progress, RenderFinished(b"%PDF-new"))

        await self._executor().execute(self.claim)

        self.assertEqual(
            self.translator.work,
            RenderInput(
                self.claim.run_id, b"key", (2,), {self.block_id: BlockEdit("mine")}, b"%PDF-old"
            ),
        )
        self.runs.add_event.assert_called_once_with(self.claim, progress, ())
        self.runs.complete_render.assert_called_once_with(self.claim, b"%PDF-new")
        self.runs.complete.assert_not_called()
        self.runs.load_render_input.assert_called_once_with(self.claim)

    async def test_result_gone(self) -> None:
        """Without the stored PDF there is nothing to render on."""
        self.claim = replace(self.claim, render=RenderJob(None, None))

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.RENDERING_FAILED)
        self.runs.load_render_input.assert_not_called()

    async def test_render_failed(self) -> None:
        """The translator's error ends the rendering."""
        self.translator = ScriptedTranslator(
            failure=TranslationFailed(RunError.RENDERING_FAILED)
        )

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.RENDERING_FAILED)
        self.runs.complete_render.assert_not_called()

    async def test_render_failed_because_of_the_provider(self) -> None:
        """A rendering keeps the provider's answer too."""
        self.translator = ScriptedTranslator(
            failure=TranslationFailed(
                RunError.RENDERING_FAILED, RunErrorCause.MODEL_NOT_FOUND
            )
        )

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.RENDERING_FAILED, RunErrorCause.MODEL_NOT_FOUND)
        self.runs.complete_render.assert_not_called()


class ExtractionOutcomeTest(OutcomeTestCase):
    """How a text extraction can end."""

    def setUp(self) -> None:
        """A claim whose model has a credential."""
        super().setUp()
        self.model = self.claim.llm.default
        self.finished = ExtractionFinished((ExtractedPage(1, "text"),), 7, True)
        self.translator = ExtractingTranslator(self.finished)
        self.claim = self._extraction(self.model)

    def _extraction(self, model: LlmStepSettings | None) -> ExtractionClaim:
        options = TextExtractionOptions("eng", ocr_engine=OcrEngine.LLM_OCR)
        return ExtractionClaim(uuid7(), 1, uuid7(), uuid7(), options, model)

    async def test_saves_events_and_completes(self) -> None:
        """The text is saved with the end, and only the OCR model is opened."""
        counts = TokenCounts(10, 5, 1, 0)
        progress = EventDetails(
            RunEventType.STEP_COMPLETED,
            RunStepName.OCR,
            tokens_so_far=(StepTokens(LlmStep.OCR, counts),),
        )
        self.translator = ExtractingTranslator(progress, self.finished)

        await self._executor().execute(self.claim)

        self.runs.add_event.assert_called_once_with(
            self.claim,
            progress,
            (TokenUsage(LlmStep.OCR, LlmProvider.OPENAI, "model", counts),),
        )
        self.runs.complete_extraction.assert_called_once_with(
            self.claim, self.finished.pages, 7, cache_hit=True
        )
        self.runs.complete.assert_not_called()
        self.assertEqual(self.messenger.events_saved.call_count, 2)
        self.llm.load_credentials.assert_called_once_with(
            self.claim.user_id, {self.model.credential_id}
        )
        access = ModelAccess(
            "openai/model",
            "https://llm.example.com",
            True,
            "plain",
            None,
            None,
            LlmProvider.OPENAI,
            "model",
        )
        self.assertEqual(
            self.translator.calls,
            [
                (
                    self.claim.user_id,
                    self.files.load_content.return_value,
                    self.claim.options,
                    access,
                )
            ],
        )

    async def test_without_a_model(self) -> None:
        """No credential is read."""
        self.claim = self._extraction(None)

        await self._executor().execute(self.claim)

        self.assertIsNone(self.translator.calls[0][3])
        self.llm.load_credentials.assert_not_called()
        self.runs.complete_extraction.assert_called_once()

    async def test_deleted_credential(self) -> None:
        """Gone since the extraction was queued, as for a translation."""
        self.llm.load_credentials.return_value = {}

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.CREDENTIAL_UNAVAILABLE)
        self.assertEqual(self.translator.calls, [])

    async def test_failed_because_of_the_provider(self) -> None:
        """With the errors of the OCR step of a translation."""
        cause = RunErrorCause.PROVIDER_AUTH_FAILED
        self.translator = ExtractingTranslator(
            failure=TranslationFailed(RunError.OCR_FAILED, cause)
        )

        await self._executor().execute(self.claim)

        self._assert_failed(RunError.OCR_FAILED, cause)
        self.runs.complete_extraction.assert_not_called()

    async def test_canceled(self) -> None:
        """Noticed with an event."""
        self.runs.add_event.return_value = True
        progress = EventDetails(RunEventType.STEP_STARTED, RunStepName.OCR)
        self.translator = ExtractingTranslator(progress, self.finished)

        await self._executor().execute(self.claim)

        self.runs.cancel.assert_called_once_with(self.claim)
        self.runs.complete_extraction.assert_not_called()
