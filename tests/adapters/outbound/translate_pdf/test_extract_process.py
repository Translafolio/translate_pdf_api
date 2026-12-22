"""The process that reads the text of a PDF."""

import json
import os
import tempfile
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from translate_pdf.sdk import v1
from translate_pdf.sdk.v1 import (
    LlmOcrConfig,
    OcrProviderType,
    PageText,
    RunEvent,
    RunEventKind,
    RunStep,
    SdkConfig,
    TextExtraction,
)

from translate_pdf_api.adapters.outbound.translate_pdf import (
    connection_guard,
    extract_process,
    log_forwarder,
    sandbox,
)
from translate_pdf_api.adapters.outbound.translate_pdf.messages import (
    ExtractionJobJson,
    ModelJson,
)

from ....support.scripts import run_as_script
from .test_translate_process import ProcessTestCase

_MODEL: ModelJson = {
    "model": "openai/model",
    "base_url": "http://10.0.0.1/v1",
    "verify_tls": True,
    "api_key": "secret-key",
    "context_window_tokens": None,
    "max_output_tokens": None,
}


class ExtractProcessTest(ProcessTestCase):
    """The process from its job to the text."""

    def setUp(self) -> None:
        """Work in a directory of its own, with an SDK that reads two pages."""
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(directory.name)
        self.extraction_job: ExtractionJobJson = {
            "database": self.job["database"],
            "cache_scope": "user",
            "allow_private_hosts": False,
            "ocr_model": None,
            "language": "eng",
            "document_type": "document",
            "ocr_engine": "rapidocr",
            "ocr_quality": "medium",
            "pages": None,
            "no_cache": False,
        }
        self.sdk = self._replace(extract_process, "TranslationSDK")
        self.extract = self.sdk.return_value.extract_text
        self.extract.return_value = TextExtraction(
            (PageText(2, "a\0b"), PageText(4, "漫画\n")), run_id=5, cached_pages=2
        )

    def _run(self) -> None:
        self.output.truncate(0)
        self.output.seek(0)
        job = json.dumps(self.extraction_job).encode()
        self.stdin.buffer = BytesIO(job + b"\n%PDF-content")
        extract_process.main()

    def _config(self) -> SdkConfig:
        self._run()
        config = self.sdk.call_args.args[1]
        if not isinstance(config, SdkConfig):
            self.fail("No configuration")
        return config

    def test_text(self) -> None:
        """Left in a file, and only its end is reported."""
        self._run()

        self.assertEqual(
            self._written(), [{"extracted": {"sdk_run_id": 5, "cache_hit": True}}]
        )
        self.assertEqual(
            json.loads(Path("extracted.json").read_text(encoding="utf-8")),
            [{"page": 2, "text": "a\0b"}, {"page": 4, "text": "漫画\n"}],
        )
        self.isolate.assert_called_once_with(network=True)
        self.guard.install.assert_called_once_with()
        call = self.extract.call_args
        self.assertEqual(call.args, (b"%PDF-content",))
        self.assertEqual(call.kwargs["file_name"], "document.pdf")

    def test_some_pages_from_the_cache(self) -> None:
        """Not a hit unless every page came from there."""
        self.extract.return_value = TextExtraction(
            (PageText(1, ""), PageText(2, "")), run_id=5, cached_pages=1
        )

        self._run()

        self.assertEqual(
            self._written(), [{"extracted": {"sdk_run_id": 5, "cache_hit": False}}]
        )

    def test_config(self) -> None:
        """The user's scope and pages, and no guess that others could notice."""
        self.extraction_job["pages"] = [2, 4]
        self.extraction_job["no_cache"] = True

        config = self._config()

        self.assertEqual(
            (config.cache_scope, config.pages, config.no_cache, config.guess_series),
            ("user", (2, 4), True, False),
        )
        self.assertIs(config.ocr_provider, OcrProviderType.RAPIDOCR)
        self.assertEqual(config.ocr.llm_ocr, LlmOcrConfig())
        self.extraction_job["pages"] = None
        self.assertIsNone(self._config().pages)

    def test_model(self) -> None:
        """Only the OCR step has one."""
        self.extraction_job["ocr_engine"] = "llm_ocr"
        self.extraction_job["ocr_model"] = _MODEL

        config = self._config()

        self.assertIs(config.ocr_provider, OcrProviderType.LLM_OCR)
        self.assertEqual(
            (config.ocr.llm_ocr.model, config.ocr.llm_ocr.api_base),
            ("openai/model", "http://10.0.0.1/v1"),
        )

    def test_refused_url(self) -> None:
        """A URL the SDK does not accept."""
        self.sdk.side_effect = ValueError("secret url")

        self._run()

        self.assertEqual(
            self._written(),
            [{"failure": {"error": "endpoint_not_allowed", "kind": "ValueError"}}],
        )

    def test_failures(self) -> None:
        """Those of the OCR step, of a refused address and of everything else."""

        def failed_step(*_: object, **__: object) -> None:
            self.extract.call_args.kwargs["on_event"](
                RunEvent(
                    RunEventKind.STEP_FAILED, step=RunStep.OCR, error_type="ReadError"
                )
            )
            raise RuntimeError("secret")

        for failure, refused, error, kind in (
            (RuntimeError("secret"), False, "internal_error", "RuntimeError"),
            (RuntimeError("secret"), True, "endpoint_not_allowed", "RuntimeError"),
            (failed_step, False, "ocr_failed", "ReadError"),
        ):
            with self.subTest(error=error):
                self.extract.side_effect = failure
                self.guard.refused = refused

                with self.assertRaises(SystemExit) as caught:
                    self._run()

                self.assertEqual(caught.exception.code, 1)
                self.assertEqual(
                    self._written()[-1], {"failure": {"error": error, "kind": kind}}
                )
                self.assertNotIn("secret", self.output.getvalue())
        self.assertFalse(Path("extracted.json").exists())

    def test_worker_gone(self) -> None:
        """Nobody waits for the text."""
        self.extract.side_effect = BrokenPipeError

        with self.assertRaises(SystemExit) as caught:
            self._run()

        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(self.output.getvalue(), "")

    def test_as_a_script(self) -> None:
        """``python -m`` runs a job."""
        job = json.dumps(self.extraction_job).encode()
        self.stdin.buffer = BytesIO(job + b"\n%PDF-content")
        with (
            patch.object(sandbox, "isolate", Mock()),
            patch.object(connection_guard, "ConnectionGuard"),
            patch.object(log_forwarder, "LogForwarder"),
            patch.object(v1, "TranslationSDK", self.sdk),
        ):
            run_as_script(extract_process.__name__)

        self.assertIn("extracted", self._written()[-1])
