"""Execution of a claimed run by a worker."""

import asyncio
import logging
from contextlib import aclosing
from uuid import UUID

from ..domain.errors import ApplicationError
from ..domain.llm import LlmProvider, LlmStep, StoredCredential
from ..domain.run import RUN_TIME_LIMIT, RunError
from .ports import (
    Claim,
    EndpointPolicy,
    ExecutionStore,
    FileStore,
    KeyCipher,
    KeyUnreadable,
    LlmStore,
    Messenger,
    ModelAccess,
    RunLost,
    TranslationFailed,
    TranslationFinished,
    Translator,
)

logger = logging.getLogger(__name__)

# The SDK names providers by model prefix. Ollama's chat endpoint has its own.
_MODEL_PREFIXES = {LlmProvider.OLLAMA: "ollama_chat"}


class RunExecutor:
    """Translate a file, saving every event before it is sent."""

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

    async def claim(self, run_id: UUID, *, redelivered: bool) -> Claim | None:
        """Start an attempt of a run, unless there is nothing left to do."""
        claim = await asyncio.to_thread(
            self._runs.claim, run_id, redelivered=redelivered
        )
        self._messenger.events_saved()
        return claim

    async def execute(self, claim: Claim) -> None:
        """Run to the end. Cancelling this coroutine stops the translation.

        An ApplicationError means that the database can't be used, so the run has to
        be tried again later.
        """
        logger.info("Run started run_id: %s attempt: %s", claim.run_id, claim.attempt)
        try:
            async with asyncio.timeout(RUN_TIME_LIMIT.total_seconds()):
                await self._translate(claim)
        except TranslationFailed as failure:
            await self._fail(claim, failure.error)
        except TimeoutError:
            await self._fail(claim, RunError.TIMED_OUT)
        except RunLost:
            _log_lost(claim)
        except ApplicationError:
            raise
        except Exception:
            logger.exception("Run crashed run_id: %s", claim.run_id)
            await self._fail(claim, RunError.INTERNAL_ERROR)

    async def cancel(self, claim: Claim) -> None:
        """Record that a stopped run was canceled."""
        try:
            await asyncio.to_thread(self._runs.cancel, claim)
        except RunLost:
            _log_lost(claim)
        else:
            logger.info("Run canceled run_id: %s", claim.run_id)
        self._messenger.events_saved()

    async def _translate(self, claim: Claim) -> None:
        models = await asyncio.to_thread(self._model_access, claim)
        source = await asyncio.to_thread(
            self._files.load_content, claim.user_id, claim.file_id
        )
        updates = self._translator.translate(source.content, claim.options, models)
        async with aclosing(updates):
            async for update in updates:
                if isinstance(update, TranslationFinished):
                    await asyncio.to_thread(
                        self._runs.complete,
                        claim,
                        update.cache_key,
                        update.sdk_run_id,
                        cache_hit=update.cache_hit,
                    )
                    self._messenger.events_saved()
                    logger.info("Run completed run_id: %s", claim.run_id)
                    return
                cancel = await asyncio.to_thread(self._runs.add_event, claim, update)
                self._messenger.events_saved()
                if cancel:
                    await self.cancel(claim)
                    return
        raise TranslationFailed(RunError.INTERNAL_ERROR)

    async def _fail(self, claim: Claim, error: RunError) -> None:
        try:
            await asyncio.to_thread(self._runs.fail, claim, error)
        except RunLost:
            _log_lost(claim)
        else:
            logger.warning("Run failed run_id: %s error: %s", claim.run_id, error.value)
        self._messenger.events_saved()

    def _model_access(self, claim: Claim) -> dict[LlmStep, ModelAccess]:
        """Decrypt the keys of the models, right before they are needed."""
        wanted = claim.llm.credential_ids()
        stored = self._llm.load_credentials(claim.user_id, wanted)
        if stored.keys() != wanted:
            raise TranslationFailed(RunError.CREDENTIAL_UNAVAILABLE)
        for value in stored.values():
            base_url = value.credential.base_url
            if base_url is not None and not self._endpoints.allows(base_url):
                raise TranslationFailed(RunError.ENDPOINT_NOT_ALLOWED)
        keys = {
            credential_id: self._decrypt(claim.user_id, value)
            for credential_id, value in stored.items()
        }
        models: dict[LlmStep, ModelAccess] = {}
        for step in LlmStep:
            settings = claim.llm.for_step(step)
            credential = stored[settings.credential_id].credential
            prefix = _MODEL_PREFIXES.get(credential.provider, credential.provider.value)
            models[step] = ModelAccess(
                provider_model=f"{prefix}/{settings.model}",
                base_url=credential.base_url,
                verify_tls=credential.verify_tls,
                api_key=keys[settings.credential_id],
                context_window_tokens=settings.context_window_tokens,
                max_output_tokens=settings.max_output_tokens,
            )
        return models

    def _decrypt(self, user_id: UUID, value: StoredCredential) -> str | None:
        if value.key is None:
            return None
        try:
            return self._cipher.decrypt(value.key, user_id, value.credential.id)
        except KeyUnreadable:
            logger.error("Stored LLM key is unreadable; was CREDENTIALS_KEY changed?")
            raise TranslationFailed(RunError.CREDENTIAL_UNAVAILABLE) from None


def _log_lost(claim: Claim) -> None:
    logger.warning("Run lost run_id: %s attempt: %s", claim.run_id, claim.attempt)
