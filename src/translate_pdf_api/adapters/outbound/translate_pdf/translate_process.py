"""Process that translates one PDF with the SDK.

Reads a JobJson line and then the PDF from standard input, so keys never appear in
arguments or environment variables. Writes one UpdateJson per line.
"""

import json
import os
import resource
import sys
from threading import Lock
from typing import TextIO

from translate_pdf.sdk.v1 import (
    DatabaseConfig,
    DocumentType,
    Language,
    LlmConfig,
    LlmOcrConfig,
    OCRConfig,
    OCRDpi,
    OcrEngineUnavailableError,
    OcrProviderType,
    RunEvent,
    RunEventKind,
    RunStep,
    SdkConfig,
    Text2PdfConfig,
    TranslationProviderConfig,
    TranslationSDK,
)

from ....domain.llm import LlmStep
from ....domain.run import OcrEngine, RunError, RunEventType, RunStepName
from .connection_guard import ConnectionGuard
from .log_forwarder import LogForwarder
from .messages import DatabaseJson, JobJson, ModelJson, UpdateJson
from .sandbox import isolate

# The same for every file: the SDK stores it where all users' runs can meet.
_FILE_NAME = "document.pdf"

_STEPS = {
    RunStep.OCR: RunStepName.OCR,
    RunStep.TRANSLATION: RunStepName.TRANSLATION,
    RunStep.RENDERING: RunStepName.RENDERING,
}
_STEP_ERRORS = {
    RunStep.OCR: RunError.OCR_FAILED,
    RunStep.TRANSLATION: RunError.TRANSLATION_FAILED,
    RunStep.RENDERING: RunError.RENDERING_FAILED,
}
_EVENT_TYPES = {
    RunEventKind.CACHE_HIT: RunEventType.CACHE_HIT,
    RunEventKind.STEP_STARTED: RunEventType.STEP_STARTED,
    RunEventKind.PAGE_COMPLETED: RunEventType.PAGE_COMPLETED,
    RunEventKind.STEP_COMPLETED: RunEventType.STEP_COMPLETED,
    RunEventKind.STEP_FAILED: RunEventType.STEP_FAILED,
}


class Reporter:
    """Write updates, and remember which step failed."""

    def __init__(self, output: TextIO) -> None:
        self._output = output
        # The SDK also logs from its own threads.
        self._lock = Lock()
        self.step_error: RunError | None = None
        self.step_error_kind: str | None = None

    def write(self, update: UpdateJson) -> None:
        """Send one update at once."""
        line = json.dumps(update) + "\n"
        with self._lock:
            self._output.write(line)
            self._output.flush()

    def on_event(self, event: RunEvent) -> None:
        """Pass an SDK event on."""
        type_ = _EVENT_TYPES.get(event.kind)
        if type_ is None:
            # The server reports the start of the run itself.
            return
        error: RunError | None = None
        if event.kind is RunEventKind.STEP_FAILED and event.step is not None:
            error = (
                RunError.OCR_ENGINE_UNAVAILABLE
                if event.error_type == OcrEngineUnavailableError.__name__
                else _STEP_ERRORS[event.step]
            )
            self.step_error = error
            self.step_error_kind = event.error_type
        self.write(
            {
                "event": {
                    "type": type_.value,
                    "step": None if event.step is None else _STEPS[event.step].value,
                    "page": event.page,
                    "completed_pages": event.completed_pages,
                    "cached_pages": event.cached_pages,
                    "total_pages": event.total_pages,
                    "error": None if error is None else error.value,
                }
            }
        )


def main() -> None:
    """Translate the PDF and report its progress and result."""
    # It needs the database and the LLM provider.
    isolate(network=True)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # Libraries may print to standard output, so the updates get a private copy.
    reporter = Reporter(os.fdopen(os.dup(1), "w", encoding="utf-8"))
    os.dup2(2, 1)
    LogForwarder(reporter.write).install()
    job: JobJson = json.loads(sys.stdin.buffer.readline())
    content = sys.stdin.buffer.read()
    guard = ConnectionGuard()
    if not job["allow_private_hosts"]:
        guard.install()
    try:
        sdk = TranslationSDK(_database(job["database"]), _config(job))
    except ValueError as error:
        # Everything else was checked before, so it is a URL the SDK refuses.
        reporter.write(
            {
                "failure": {
                    "error": RunError.ENDPOINT_NOT_ALLOWED.value,
                    "kind": type(error).__name__,
                }
            }
        )
        return
    try:
        result = sdk.translate(
            content, file_name=_FILE_NAME, on_event=reporter.on_event
        )
    except BrokenPipeError:
        # The worker is gone, so nobody waits for the result.
        sys.exit(1)
    except Exception as error:
        # Provider errors can hold document text, so only their kind is passed on.
        step_error = reporter.step_error or RunError.INTERNAL_ERROR
        if guard.refused:
            step_error = RunError.ENDPOINT_NOT_ALLOWED
        kind = reporter.step_error_kind or type(error).__name__
        reporter.write({"failure": {"error": step_error.value, "kind": kind}})
        raise SystemExit(1) from error
    reporter.write(
        {
            "result": {
                "cache_key": result.cache_key,
                "sdk_run_id": result.run_id,
                "cache_hit": result.cache_hit,
            }
        }
    )


def _database(value: DatabaseJson) -> DatabaseConfig:
    return DatabaseConfig(
        host=value["host"],
        port=value["port"],
        database=value["database"],
        user=value["user"],
        password=value["password"],
        application_name="translate_pdf_api run",
    )


def _config(job: JobJson) -> SdkConfig:
    models = {LlmStep(step): value for step, value in job["models"].items()}
    engine = OcrEngine(job["ocr_engine"])
    pages = job["pages"]
    return SdkConfig(
        ocr_provider=OcrProviderType(engine.value),
        ocr=OCRConfig(
            ocr_language=Language(job["source_language"]),
            ocr_dpi=OCRDpi[job["ocr_quality"].upper()],
            # An unused model stays at its default, or it would cause cache misses.
            llm_ocr=_model(LlmOcrConfig, models[LlmStep.OCR])
            if engine is OcrEngine.LLM_OCR
            else LlmOcrConfig(),
            document_type=DocumentType(job["document_type"]),
        ),
        text2pdf=Text2PdfConfig(
            # Never left out: the SDK would fall back to a local Ollama model.
            layout=_model(LlmConfig, models[LlmStep.LAYOUT]),
            font_selection=_model(LlmConfig, models[LlmStep.FONT_SELECTION]),
        ),
        translation=_model(TranslationProviderConfig, models[LlmStep.TRANSLATION]),
        target_language=Language(job["target_language"]),
        no_cache=job["no_cache"],
        series=job["series"],
        # Series are shared, so a guess could apply another user's glossary.
        guess_series=False,
        # Otherwise a result would tell that another user has the same PDF.
        cache_scope=job["cache_scope"],
        pages=None if pages is None else tuple(pages),
    )


def _model[T: LlmConfig](type_: type[T], value: ModelJson) -> T:
    return type_(
        model=value["model"],
        api_base=value["base_url"],
        context_window_tokens=value["context_window_tokens"],
        max_output_tokens=value["max_output_tokens"],
        api_key=value["api_key"],
        verify_tls=value["verify_tls"],
        # A custom endpoint was checked; what it redirects to was not.
        follow_redirects=value["base_url"] is None,
    )


if __name__ == "__main__":
    main()
