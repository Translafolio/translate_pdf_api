"""Execution of a claimed run by a worker."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable, Collection, Coroutine
from contextlib import aclosing
from uuid import UUID

from ..domain.errors import ApplicationError
from ..domain.llm import (
    LlmCredential,
    LlmProvider,
    LlmStep,
    LlmStepSettings,
    StoredCredential,
)
from ..domain.run import (
    HEARTBEAT_INTERVAL,
    RUN_TIME_LIMIT,
    EventDetails,
    ProviderDiagnostic,
    RunError,
    RunErrorCause,
)
from ..domain.token_meter import TokenMeter
from ..domain.token_usage import StepTokens, TokenUsage
from .ports import (
    AnyClaim,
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
    RunClaim,
    RunLost,
    TranslationFailed,
    TranslationFinished,
    Translator,
)

logger = logging.getLogger(__name__)

# The SDK names providers by model prefix. Ollama's chat endpoint has its own.
_MODEL_PREFIXES = {LlmProvider.OLLAMA: "ollama_chat"}
# Names that Groq itself starts with "groq/".
_GROQ_OWN_MODELS = frozenset({"groq/compound", "groq/compound-mini"})

# A credential with its key in plain text, if it has one.
type _OpenCredential = tuple[LlmCredential, str | None]


class RunExecutor:
    """Translate or read a file, saving every event before it is sent."""

    def __init__(
        self,
        runs: ExecutionStore,
        files: FileStore,
        llm: LlmStore,
        cipher: KeyCipher,
        endpoints: EndpointPolicy,
        translator: Translator,
        messenger: Messenger,
    ) -> None:
        self._runs = runs
        self._files = files
        self._llm = llm
        self._cipher = cipher
        self._endpoints = endpoints
        self._translator = translator
        self._messenger = messenger

    async def claim(self, run_id: UUID) -> AnyClaim | None:
        """Start an attempt of a run, unless there is nothing left to do."""
        claim = await asyncio.to_thread(self._runs.claim, run_id)
        self._messenger.events_saved()
        return claim

    async def execute(self, claim: AnyClaim) -> None:
        """Run to the end. Cancelling this coroutine stops the work.

        An ApplicationError means that the database can't be used, so the run has to
        be tried again later.
        """
        logger.info("Run started run_id: %s attempt: %s", claim.run_id, claim.attempt)
        try:
            async with asyncio.timeout(RUN_TIME_LIMIT.total_seconds()):
                await self._work_alive(claim)
        except TranslationFailed as failure:
            await self._fail(claim, failure.error, failure.cause, failure.diagnostic)
        except TimeoutError:
            await self._fail(claim, RunError.TIMED_OUT)
        except RunLost:
            _log_lost(claim)
        except ApplicationError:
            raise
        except Exception:
            logger.exception("Run crashed run_id: %s", claim.run_id)
            await self._fail(claim, RunError.INTERNAL_ERROR)

    async def cancel(self, claim: RunClaim) -> None:
        """Record that a stopped run was canceled."""
        try:
            await asyncio.to_thread(self._runs.cancel, claim)
        except RunLost:
            _log_lost(claim)
        else:
            logger.info("Run canceled run_id: %s", claim.run_id)
        self._messenger.events_saved()

    async def release(self, claim: RunClaim) -> None:
        """Give a run back because this worker is stopping."""
        try:
            await asyncio.to_thread(self._runs.release, claim)
        except RunLost:
            _log_lost(claim)
        except ApplicationError:
            # The database is unavailable. The run is recovered as one of a lost worker.
            logger.warning("Run not released run_id: %s", claim.run_id)
        else:
            logger.info("Run released run_id: %s", claim.run_id)
        self._messenger.events_saved()

    async def _work_alive(self, claim: AnyClaim) -> None:
        """Work while showing signs of life, so that nobody else takes the run."""
        work = asyncio.create_task(self._work(claim))
        heartbeat = asyncio.create_task(self._until_canceled(claim))
        tasks = {work, heartbeat}
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            ended = {task for task in tasks if task.done()}
            for task in tasks - ended:
                task.cancel()
            await asyncio.wait(tasks)
        if work in ended:
            work.result()
        else:
            heartbeat.result()
            await self.cancel(claim)

    def _work(self, claim: AnyClaim) -> Coroutine[object, object, None]:
        """Return what the claimed run has to do."""
        if isinstance(claim, ExtractionClaim):
            return self._extract_text(claim)
        if claim.render is None:
            return self._translate(claim)
        return self._render(claim, claim.render)

    async def _until_canceled(self, claim: RunClaim) -> None:
        """Show signs of life until the user cancels, or raise RunLost."""
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL.total_seconds())
            try:
                if await asyncio.to_thread(self._runs.heartbeat, claim):
                    return
            except ApplicationError:
                # The database may be back before the next one.
                logger.warning("Heartbeat failed run_id: %s", claim.run_id)

    async def _translate(self, claim: Claim) -> None:
        models = await asyncio.to_thread(self._model_access, claim)
        source = await asyncio.to_thread(
            self._files.load_content, claim.user_id, claim.file_id
        )
        updates = self._translator.translate(
            claim.user_id, source, claim.options, models
        )
        await self._follow(claim, models, updates, self._complete_translation)

    async def _render(self, claim: Claim, job: RenderJob) -> None:
        """Render pages of a completed run again, with its edits."""
        if job.cache_key is None:
            raise TranslationFailed(RunError.RENDERING_FAILED)
        models = await asyncio.to_thread(self._model_access, claim)
        source = await asyncio.to_thread(
            self._files.load_content, claim.user_id, claim.file_id
        )
        edits, base_pdf = await asyncio.to_thread(self._runs.load_render_input, claim)
        updates = self._translator.render(
            claim.user_id,
            source,
            claim.options,
            models,
            RenderInput(claim.run_id, job.cache_key, job.pages, edits, base_pdf),
        )
        await self._follow(claim, models, updates, self._complete_render)

    async def _extract_text(self, claim: ExtractionClaim) -> None:
        """Read the pages of a file, and keep their text."""
        model = await asyncio.to_thread(self._ocr_access, claim)
        source = await asyncio.to_thread(
            self._files.load_content, claim.user_id, claim.file_id
        )
        updates = self._translator.extract_text(
            claim.user_id, source, claim.options, model
        )
        # The OCR step is the only one that runs, so no other can use tokens.
        models = {} if model is None else {LlmStep.OCR: model}
        await self._follow(claim, models, updates, self._complete_extraction)

    async def _follow[C: RunClaim, T](
        self,
        claim: C,
        models: dict[LlmStep, ModelAccess],
        updates: AsyncGenerator[EventDetails | T],
        complete: Callable[[C, T], None],
    ) -> None:
        """Save each event until the work finishes, or stop it when canceled."""
        meter = TokenMeter()
        async with aclosing(updates):
            async for update in updates:
                if not isinstance(update, EventDetails):
                    await asyncio.to_thread(complete, claim, update)
                    self._messenger.events_saved()
                    logger.info("Run completed run_id: %s", claim.run_id)
                    return
                usage = _token_usage(meter.advance(update), models)
                cancel = await asyncio.to_thread(
                    self._runs.add_event, claim, update, usage
                )
                self._messenger.events_saved()
                if cancel:
                    break
            else:
                raise TranslationFailed(RunError.INTERNAL_ERROR)
        # The work has stopped by now, so it stores nothing after this.
        await self.cancel(claim)

    def _complete_translation(self, claim: Claim, update: TranslationFinished) -> None:
        self._runs.complete(
            claim, update.cache_key, update.sdk_run_id, cache_hit=update.cache_hit
        )

    def _complete_render(self, claim: Claim, update: RenderFinished) -> None:
        self._runs.complete_render(claim, update.content)

    def _complete_extraction(
        self, claim: ExtractionClaim, update: ExtractionFinished
    ) -> None:
        self._runs.complete_extraction(
            claim, update.pages, update.sdk_run_id, cache_hit=update.cache_hit
        )

    async def _fail(
        self,
        claim: RunClaim,
        error: RunError,
        cause: RunErrorCause | None = None,
        diagnostic: ProviderDiagnostic | None = None,
    ) -> None:
        try:
            await asyncio.to_thread(self._runs.fail, claim, error, cause, diagnostic)
        except RunLost:
            _log_lost(claim)
        else:
            logger.warning(
                "Run failed run_id: %s error: %s cause: %s",
                claim.run_id,
                error.value,
                None if cause is None else cause.value,
            )
        self._messenger.events_saved()

    def _model_access(self, claim: Claim) -> dict[LlmStep, ModelAccess]:
        """Return the model of every step of a translation."""
        opened = self._open_credentials(claim.user_id, claim.llm.credential_ids())
        return {
            step: _access(claim.llm.for_step(step), opened) for step in LlmStep
        }

    def _ocr_access(self, claim: ExtractionClaim) -> ModelAccess | None:
        """Return the model that reads the pages, if one does."""
        if claim.ocr_model is None:
            return None
        wanted = {claim.ocr_model.credential_id}
        return _access(
            claim.ocr_model, self._open_credentials(claim.user_id, wanted)
        )

    def _open_credentials(
        self, user_id: UUID, wanted: Collection[UUID]
    ) -> dict[UUID, _OpenCredential]:
        """Decrypt the keys of credentials, right before they are needed."""
        stored = self._llm.load_credentials(user_id, wanted)
        if stored.keys() != set(wanted):
            raise TranslationFailed(RunError.CREDENTIAL_UNAVAILABLE)
        for value in stored.values():
            base_url = value.credential.base_url
            if base_url is not None and not self._endpoints.allows(
                base_url, verify_tls=value.credential.verify_tls, provider=value.credential.provider
            ):
                raise TranslationFailed(RunError.ENDPOINT_NOT_ALLOWED)
        return {
            credential_id: (value.credential, self._decrypt(user_id, value))
            for credential_id, value in stored.items()
        }

    def _decrypt(self, user_id: UUID, value: StoredCredential) -> str | None:
        if value.key is None:
            return None
        try:
            return self._cipher.decrypt(value.key, user_id, value.credential.id)
        except KeyUnreadable:
            logger.error("Stored LLM key is unreadable; was CREDENTIALS_KEY changed?")
            raise TranslationFailed(RunError.CREDENTIAL_UNAVAILABLE) from None


def _log_lost(claim: RunClaim) -> None:
    logger.warning("Run lost run_id: %s attempt: %s", claim.run_id, claim.attempt)


def _token_usage(
    used: tuple[StepTokens, ...], models: dict[LlmStep, ModelAccess]
) -> tuple[TokenUsage, ...]:
    """Name the models that used the tokens."""
    return tuple(
        TokenUsage(
            item.step, models[item.step].provider, models[item.step].model, item.counts
        )
        for item in used
    )


def _access(
    settings: LlmStepSettings, opened: dict[UUID, _OpenCredential]
) -> ModelAccess:
    """Put together what a step needs to call its model."""
    credential, api_key = opened[settings.credential_id]
    return ModelAccess(
        provider_model=_provider_model(credential.provider, settings.model),
        base_url=credential.base_url,
        verify_tls=credential.verify_tls,
        api_key=api_key,
        context_window_tokens=settings.context_window_tokens,
        max_output_tokens=settings.max_output_tokens,
        provider=credential.provider,
        model=settings.model,
    )


def _provider_model(provider: LlmProvider, model: str) -> str:
    """Name the model as the SDK wants it, once, even if it was saved with its prefix."""
    prefix = _MODEL_PREFIXES.get(provider, provider.value)
    if _has_own_prefix(provider, model):
        return f"{prefix}/{model}"
    for written in (f"{prefix}/", f"{provider.value}/"):
        if model.startswith(written) and len(model) > len(written):
            model = model.removeprefix(written)
            break
    return f"{prefix}/{model}"


def _has_own_prefix(provider: LlmProvider, model: str) -> bool:
    """Tell whether the provider's own name for the model starts with its prefix."""
    if provider is LlmProvider.GROQ:
        return model in _GROQ_OWN_MODELS
    # OpenRouter writes vendor/model, so a prefix before that leaves another slash.
    return (
        provider is LlmProvider.OPENROUTER
        and model.startswith("openrouter/")
        and model.count("/") == 1
    )
