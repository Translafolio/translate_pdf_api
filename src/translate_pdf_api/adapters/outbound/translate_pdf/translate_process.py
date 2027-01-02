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
from uuid import UUID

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
    TextEdit,
    TranslationProviderConfig,
    TranslationSDK,
)

from ....domain.llm import LlmStep
from ....domain.run import OcrEngine, RunError, RunEventType, RunStepName
from .connection_guard import ConnectionGuard
from .library import machine_block
from .log_forwarder import LogForwarder
from .messages import (
    BlockEditJson,
    DatabaseJson,
    FailureJson,
    JobJson,
    ModelJson,
    RenderJson,
    UpdateJson,
)
from .provider_errors import provider_diagnostic

# The same for every file: the SDK stores it where all users' runs can meet.
FILE_NAME = "document.pdf"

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
                    "tokens": [
                        {
                            # Both use the same names.
                            "step": LlmStep(usage.purpose.value).value,
                            "prompt_tokens": usage.prompt_tokens,
                            "completion_tokens": usage.completion_tokens,
                            "calls": usage.calls,
                            "unreported_calls": usage.calls - usage.reported_calls,
                        }
                        for usage in event.token_usage
                    ],
                }
            }
        )


def start() -> Reporter:
    """Prepare this process, which is isolated already, and return its reporter."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # Libraries may print to standard output, so the updates get a private copy.
    reporter = Reporter(os.fdopen(os.dup(1), "w", encoding="utf-8"))
    os.dup2(2, 1)
    LogForwarder(reporter.write).install()
    return reporter


def guard_connections(*, allow_private_hosts: bool) -> ConnectionGuard:
    """Refuse connections to private addresses, unless the server allows them."""
    guard = ConnectionGuard()
    if not allow_private_hosts:
        guard.install()
    return guard


def main() -> None:
    """Translate the PDF, or render a run's pages again, and report the progress."""
    reporter = start()
    job: JobJson = json.loads(sys.stdin.buffer.readline())
    render = job["render"]
    base_pdf = (
        sys.stdin.buffer.read(render["base_size"])
        if render is not None and render["base_size"]
        else None
    )
    content = sys.stdin.buffer.read()
    guard = guard_connections(allow_private_hosts=job["allow_private_hosts"])
    try:
        sdk = TranslationSDK(database_config(job["database"]), _config(job))
    except ValueError as error:
        report_refused_url(reporter, error)
        return
    if render is not None:
        _render(sdk, reporter, guard, render, content, base_pdf)
        return
    try:
        result = sdk.translate(
            content, file_name=FILE_NAME, on_event=reporter.on_event
        )
    except BrokenPipeError:
        # The worker is gone, so nobody waits for the result.
        sys.exit(1)
    except Exception as error:
        report_failure(reporter, guard, error, RunError.INTERNAL_ERROR)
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


def _render(
    sdk: TranslationSDK,
    reporter: Reporter,
    guard: ConnectionGuard,
    render: RenderJson,
    content: bytes,
    base_pdf: bytes | None,
) -> None:
    """Render pages of a completed run again with its edits, and hand over the PDF.

    Edits are matched to the blocks as they are read now. Those of blocks that a rerun
    read differently match none and are left out.
    """
    cache_key = render["cache_key"]
    pages = render["pages"]
    try:
        blocks = sdk.load_text_blocks(cache_key)
        if blocks is None:
            raise LookupError("The stored PDF is gone")
        run_id = UUID(render["run_id"])
        stored = render["edits"]
        edits = [
            _sdk_edit(block.page, block.index, block.source_text, edit)
            for block in blocks
            if (edit := stored.get(str(machine_block(block).id_in(run_id)))) is not None
        ]
        edits.extend(
            _sdk_edit(page, None, "", edit)
            for _, edit in sorted(stored.items())
            if (page := edit["added_page"]) is not None
        )
        rendered = sdk.render_pdf(
            content,
            cache_key,
            edits,
            pages=None if pages is None else tuple(pages),
            base_pdf=base_pdf,
            file_name=FILE_NAME,
            on_event=reporter.on_event,
        )
    except BrokenPipeError:
        sys.exit(1)
    except Exception as error:
        report_failure(reporter, guard, error, RunError.RENDERING_FAILED)
        raise SystemExit(1) from error
    with os.fdopen(render["result"], "wb") as result:
        result.write(rendered.content)
    reporter.write({"rendered": {"page_count": rendered.page_count}})


def _sdk_edit(
    page: int, index: int | None, source_text: str, edit: BlockEditJson
) -> TextEdit:
    box = edit["bbox"]
    return TextEdit(
        page,
        index,
        source_text,
        edit["translated_text"],
        bbox=None if box is None else (box[0], box[1], box[2], box[3]),
        background_enabled=edit["background_enabled"],
        background_color=edit["background_color"],
        background_opacity=edit["background_opacity"],
        text_opacity=edit["text_opacity"],
        font_size=edit["font_size"],
        show_original=edit["show_original"],
    )


def report_refused_url(reporter: Reporter, error: ValueError) -> None:
    """Report settings that the SDK does not take.

    Everything else was checked before, so it is a URL the SDK refuses.
    """
    reporter.write(
        {
            "failure": {
                "error": RunError.ENDPOINT_NOT_ALLOWED.value,
                "kind": type(error).__name__,
            }
        }
    )


def report_failure(
    reporter: Reporter, guard: ConnectionGuard, error: Exception, default: RunError
) -> None:
    """Report why the work stopped."""
    step_error = reporter.step_error or default
    if guard.refused:
        step_error = RunError.ENDPOINT_NOT_ALLOWED
    kind = reporter.step_error_kind or type(error).__name__
    failure: FailureJson = {"error": step_error.value, "kind": kind}
    diagnostic = provider_diagnostic(step_error, kind, error)
    if diagnostic:
        failure["kind"] = diagnostic["kind"]
        failure["diagnostic"] = diagnostic
    reporter.write({"failure": failure})


def database_config(value: DatabaseJson) -> DatabaseConfig:
    """Describe the connection to the SDK's cache."""
    return DatabaseConfig(
        host=value["host"],
        port=value["port"],
        database=value["database"],
        user=value["user"],
        password=value["password"],
        application_name="translate_pdf_api run",
    )


def ocr_config(
    language: str, quality: str, document_type: str, model: ModelJson | None
) -> OCRConfig:
    """Describe the OCR step, in the same way for all runs, which share its cache."""
    return OCRConfig(
        ocr_language=Language(language),
        ocr_dpi=OCRDpi[quality.upper()],
        # An unused model stays at its default, or it would cause cache misses.
        llm_ocr=LlmOcrConfig() if model is None else _model(LlmOcrConfig, model),
        document_type=DocumentType(document_type),
    )


def _config(job: JobJson) -> SdkConfig:
    models = {LlmStep(step): value for step, value in job["models"].items()}
    engine = OcrEngine(job["ocr_engine"])
    pages = job["pages"]
    return SdkConfig(
        ocr_provider=OcrProviderType(engine.value),
        ocr=ocr_config(
            job["source_language"],
            job["ocr_quality"],
            job["document_type"],
            models[LlmStep.OCR] if engine is OcrEngine.LLM_OCR else None,
        ),
        text2pdf=Text2PdfConfig(
            # Never left out: the SDK would fall back to a local Ollama model.
            layout=_model(LlmConfig, models[LlmStep.LAYOUT]),
            font_selection=_model(LlmConfig, models[LlmStep.FONT_SELECTION]),
        ),
        translation=_model(TranslationProviderConfig, models[LlmStep.TRANSLATION]),
        target_language=Language(job["target_language"]),
        no_cache=job["no_cache"],
        # The SDK's glossaries are shared, so a guess could apply another user's terms.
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
