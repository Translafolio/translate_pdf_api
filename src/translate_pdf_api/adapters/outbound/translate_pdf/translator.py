"""Translations in processes of their own."""

import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import AsyncGenerator, Mapping
from tempfile import TemporaryDirectory
from uuid import UUID

from ....application.ports import ModelAccess, TranslationFailed, TranslationFinished
from ....domain.llm import LlmStep
from ....domain.run import (
    EventDetails,
    RunError,
    RunEventType,
    RunOptions,
    RunStepName,
)
from .messages import DatabaseJson, EventJson, JobJson, LogJson, UpdateJson

logger = logging.getLogger(__name__)

_MODULE = "translate_pdf_api.adapters.outbound.translate_pdf.translate_process"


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
        job = json.dumps(self._job(user_id, options, models)).encode("utf-8") + b"\n"
        with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-m",
                _MODULE,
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
                },
                cwd=directory,
                # Its own process group, so that its OCR workers stop with it.
                start_new_session=True,
            )
            try:
                await _send(process, job, content)
                if process.stdout is not None:
                    async for line in process.stdout:
                        update: UpdateJson = json.loads(line)
                        if "log" in update:
                            _log(update["log"])
                        else:
                            yield _read(update)
                logger.warning(
                    "Translation process died exit_code: %s", await process.wait()
                )
                raise TranslationFailed(RunError.INTERNAL_ERROR)
            finally:
                _kill_group(process.pid)
                await process.wait()

    def _job(
        self, user_id: UUID, options: RunOptions, models: dict[LlmStep, ModelAccess]
    ) -> JobJson:
        return {
            "database": self._database,
            "cache_scope": str(user_id),
            "allow_private_hosts": self._allow_private_hosts,
            "models": {
                step.value: {
                    "model": model.provider_model,
                    "base_url": model.base_url,
                    "verify_tls": model.verify_tls,
                    "api_key": model.api_key,
                    "context_window_tokens": model.context_window_tokens,
                    "max_output_tokens": model.max_output_tokens,
                }
                for step, model in models.items()
            },
            "source_language": options.source_language,
            "target_language": options.target_language,
            "document_type": options.document_type.value,
            "ocr_engine": options.ocr_engine.value,
            "ocr_quality": options.ocr_quality.value,
            "pages": None if options.pages is None else list(options.pages),
            "series": options.series,
            "no_cache": options.no_cache,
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


def _log(line: LogJson) -> None:
    logging.getLogger(line["logger"]).log(line["level"], "%s", line["message"])


def _read(update: UpdateJson) -> EventDetails | TranslationFinished:
    if "failure" in update:
        failure = update["failure"]
        logger.warning("Translation failed kind: %s", failure["kind"])
        raise TranslationFailed(RunError(failure["error"]))
    if "result" in update:
        result = update["result"]
        return TranslationFinished(
            cache_key=bytes.fromhex(result["cache_key"]),
            sdk_run_id=result["sdk_run_id"],
            cache_hit=result["cache_hit"],
        )
    return _event(update["event"])


def _event(value: EventJson) -> EventDetails:
    return EventDetails(
        type=RunEventType(value["type"]),
        step=None if value["step"] is None else RunStepName(value["step"]),
        page=value["page"],
        completed_pages=value["completed_pages"],
        cached_pages=value["cached_pages"],
        total_pages=value["total_pages"],
        error=None if value["error"] is None else RunError(value["error"]),
    )


def _kill_group(process_id: int) -> None:
    try:
        os.killpg(process_id, signal.SIGKILL)
    except ProcessLookupError:
        return
