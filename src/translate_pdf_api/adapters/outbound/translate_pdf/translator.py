"""The work of runs in processes of their own."""

import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import AsyncGenerator, Mapping
from contextlib import aclosing
from tempfile import TemporaryDirectory, TemporaryFile
from typing import IO
from uuid import UUID

from ....application.ports import (
    ExtractionFinished,
    ModelAccess,
    RenderFinished,
    RenderInput,
    TranslationFailed,
    TranslationFinished,
)
from ....domain.llm import LlmStep
from ....domain.run import (
    EventDetails,
    RunError,
    RunEventType,
    RunOptions,
    RunStepName,
)
from ....domain.text_extraction import ExtractedPage, TextExtractionOptions
from ....domain.token_usage import StepTokens, TokenCounts
from ..network.ollama import routed_url
from .messages import (
    DatabaseJson,
    EventJson,
    ExtractionJobJson,
    JobJson,
    LogJson,
    ModelJson,
    PageJson,
    RenderJson,
    UpdateJson,
    block_edit_to_json,
)
from .provider_errors import provider_cause

logger = logging.getLogger(__name__)

_PACKAGE = "translate_pdf_api.adapters.outbound.translate_pdf"
# Isolates the process before it loads the module that follows.
_SANDBOX_MODULE = f"{_PACKAGE}.sandbox"
_TRANSLATE_MODULE = f"{_PACKAGE}.translate_process"
_EXTRACT_MODULE = f"{_PACKAGE}.extract_process"


class ProcessTranslator:
    """Run the SDK in a child process, which can be stopped at any time.

    The child gets its keys and the PDF through a pipe, and almost no environment.
    """

    def __init__(
        self,
        database: DatabaseJson,
        tool_environment: Mapping[str, str],
        *,
        allow_private_hosts: bool,
    ) -> None:
        self._database = database
        self._allow_private_hosts = allow_private_hosts
        self._environment = dict(tool_environment)

    async def translate(
        self,
        user_id: UUID,
        content: bytes,
        options: RunOptions,
        models: dict[LlmStep, ModelAccess],
    ) -> AsyncGenerator[EventDetails | TranslationFinished]:
        """Report progress and then the result, or raise TranslationFailed."""
        job = self._job(user_id, options, models, None)
        # Closing this generator then stops the process at once.
        async with aclosing(self._exchange(_TRANSLATE_MODULE, job, content)) as updates:
            async for update in updates:
                yield _read_translation(update)

    async def render(
        self,
        user_id: UUID,
        content: bytes,
        options: RunOptions,
        models: dict[LlmStep, ModelAccess],
        work: RenderInput,
    ) -> AsyncGenerator[EventDetails | RenderFinished]:
        """Report the rendering step and then the PDF, or raise TranslationFailed."""
        base_pdf = work.base_pdf or b""
        with TemporaryFile() as result:
            render: RenderJson = {
                "run_id": str(work.run_id),
                "cache_key": work.cache_key.hex(),
                "pages": None if work.pages is None else list(work.pages),
                "edits": {
                    str(block_id): block_edit_to_json(edit)
                    for block_id, edit in work.edits.items()
                },
                "base_size": len(base_pdf),
                "result": result.fileno(),
            }
            job = self._job(user_id, options, models, render)
            exchange = self._exchange(
                _TRANSLATE_MODULE, job, base_pdf, content, result=result
            )
            async with aclosing(exchange) as updates:
                async for update in updates:
                    yield _read_render(update, result)

    async def extract_text(
        self,
        user_id: UUID,
        content: bytes,
        options: TextExtractionOptions,
        ocr_model: ModelAccess | None,
    ) -> AsyncGenerator[EventDetails | ExtractionFinished]:
        """Report the OCR step and then the text, or raise TranslationFailed."""
        with TemporaryFile() as result:
            job: ExtractionJobJson = {
                "database": self._database,
                "cache_scope": str(user_id),
                "allow_private_hosts": self._allow_private_hosts,
                "ocr_model": None if ocr_model is None else _model(ocr_model),
                "language": options.language,
                "document_type": options.document_type.value,
                "ocr_engine": options.ocr_engine.value,
                "ocr_quality": options.ocr_quality.value,
                "pages": None if options.pages is None else list(options.pages),
                "no_cache": options.no_cache,
                "result": result.fileno(),
            }
            exchange = self._exchange(_EXTRACT_MODULE, job, content, result=result)
            async with aclosing(exchange) as updates:
                async for update in updates:
                    yield _read_extraction(update, result)

    async def _exchange(
        self,
        module: str,
        job: JobJson | ExtractionJobJson,
        *parts: bytes,
        result: IO[bytes] | None = None,
    ) -> AsyncGenerator[UpdateJson]:
        """Start a process, send it the job, and pass on what it reports.

        The process can write to the open file ``result``, whose descriptor is in the
        job.
        """
        line = json.dumps(job).encode("utf-8") + b"\n"
        with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-m",
                _SANDBOX_MODULE,
                module,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                # It could hold document text or provider messages. The SDK's own log
                # lines don't, and come with the updates.
                stderr=asyncio.subprocess.DEVNULL,
                env=self._environment
                | {
                    "HOME": directory,
                    "TMPDIR": directory,
                    # Otherwise LiteLLM downloads its price list at every start.
                    "LITELLM_LOCAL_MODEL_COST_MAP": "True",
                    # Otherwise it loads a .env file from any folder above its own, which
                    # is the server's in development.
                    "LITELLM_MODE": "PRODUCTION",
                },
                cwd=directory,
                pass_fds=() if result is None else (result.fileno(),),
                # Its own process group, so that its OCR workers stop with it.
                start_new_session=True,
            )
            try:
                await _send(process, line, *parts)
                if process.stdout is not None:
                    async for output in process.stdout:
                        update: UpdateJson = json.loads(output)
                        if "log" in update:
                            _log(update["log"])
                        else:
                            yield update
                logger.warning(
                    "Translation process died exit_code: %s", await process.wait()
                )
                raise TranslationFailed(RunError.INTERNAL_ERROR)
            finally:
                _kill_group(process.pid)
                await process.wait()

    def _job(
        self,
        user_id: UUID,
        options: RunOptions,
        models: dict[LlmStep, ModelAccess],
        render: RenderJson | None,
    ) -> JobJson:
        return {
            "database": self._database,
            "cache_scope": str(user_id),
            "allow_private_hosts": self._allow_private_hosts,
            "models": {
                step.value: _model(model) for step, model in models.items()
            },
            "source_language": options.source_language,
            "target_language": options.target_language,
            "document_type": options.document_type.value,
            "ocr_engine": options.ocr_engine.value,
            "ocr_quality": options.ocr_quality.value,
            "pages": None if options.pages is None else list(options.pages),
            "no_cache": options.no_cache,
            "render": render,
        }


async def _send(process: asyncio.subprocess.Process, *parts: bytes) -> None:
    if process.stdin is None:
        return
    try:
        process.stdin.writelines(parts)
        await process.stdin.drain()
        process.stdin.close()
    except ConnectionError:
        # It died early. Reading its output reports that.
        return


def _model(access: ModelAccess) -> ModelJson:
    return {
        "model": access.provider_model,
        "base_url": routed_url(access.provider, access.base_url),
        "verify_tls": access.verify_tls,
        "api_key": access.api_key,
        "context_window_tokens": access.context_window_tokens,
        "max_output_tokens": access.max_output_tokens,
    }


def _log(line: LogJson) -> None:
    logging.getLogger(line["logger"]).log(line["level"], "%s", line["message"])


def _read_translation(update: UpdateJson) -> EventDetails | TranslationFinished:
    _raise_failure(update)
    if "result" in update:
        result = update["result"]
        return TranslationFinished(
            cache_key=bytes.fromhex(result["cache_key"]),
            sdk_run_id=result["sdk_run_id"],
            cache_hit=result["cache_hit"],
        )
    return _event(update["event"])


def _read_render(
    update: UpdateJson, result: IO[bytes]
) -> EventDetails | RenderFinished:
    _raise_failure(update)
    if "rendered" in update:
        result.seek(0)
        return RenderFinished(content=result.read())
    return _event(update["event"])


def _read_extraction(
    update: UpdateJson, result: IO[bytes]
) -> EventDetails | ExtractionFinished:
    _raise_failure(update)
    if "extracted" in update:
        extracted = update["extracted"]
        result.seek(0)
        pages: list[PageJson] = json.load(result)
        return ExtractionFinished(
            pages=tuple(ExtractedPage(page["page"], page["text"]) for page in pages),
            sdk_run_id=extracted["sdk_run_id"],
            cache_hit=extracted["cache_hit"],
        )
    return _event(update["event"])


def _raise_failure(update: UpdateJson) -> None:
    if "failure" in update:
        failure = update["failure"]
        logger.warning("Translation failed kind: %s", failure["kind"])
        error = RunError(failure["error"])
        raise TranslationFailed(
            error, provider_cause(error, failure["kind"]), failure.get("diagnostic")
        )


def _event(value: EventJson) -> EventDetails:
    return EventDetails(
        type=RunEventType(value["type"]),
        step=None if value["step"] is None else RunStepName(value["step"]),
        page=value["page"],
        completed_pages=value["completed_pages"],
        cached_pages=value["cached_pages"],
        total_pages=value["total_pages"],
        error=None if value["error"] is None else RunError(value["error"]),
        tokens_so_far=tuple(
            StepTokens(
                LlmStep(tokens["step"]),
                TokenCounts(
                    prompt_tokens=tokens["prompt_tokens"],
                    completion_tokens=tokens["completion_tokens"],
                    calls=tokens["calls"],
                    unreported_calls=tokens["unreported_calls"],
                ),
            )
            for tokens in value["tokens"]
        ),
    )


def _kill_group(process_id: int) -> None:
    try:
        os.killpg(process_id, signal.SIGKILL)
    except ProcessLookupError:
        return
