"""Settings of the SDK in a translation process."""

import json
import os
import resource
import sys
import unittest
from io import BytesIO, StringIO
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid7

from translate_pdf.sdk import v1
from translate_pdf.sdk.v1 import (
    LlmOcrConfig,
    LlmPurpose,
    LlmUsage,
    OcrEngineUnavailableError,
    RunEvent,
    RunEventKind,
    RunStep,
    TextBlock,
    TextEdit,
)

from translate_pdf_api.adapters.outbound.translate_pdf import (
    connection_guard,
    log_forwarder,
    translate_process,
)
from translate_pdf_api.adapters.outbound.translate_pdf.library import machine_block
from translate_pdf_api.adapters.outbound.translate_pdf.messages import (
    JobJson,
    ModelJson,
    RenderJson,
    UpdateJson,
    block_edit_to_json,
)
from translate_pdf_api.adapters.outbound.translate_pdf.translate_process import (
    Reporter,
    _config,
)
from translate_pdf_api.domain.llm import LlmStep
from translate_pdf_api.domain.run import RunError
from translate_pdf_api.domain.text_block import BlockEdit, BoundingBox

from ....support.scripts import run_as_script


def _job() -> JobJson:
    model: ModelJson = {
        "model": "openai/model",
        "base_url": None,
        "verify_tls": True,
        "api_key": None,
        "context_window_tokens": None,
        "max_output_tokens": None,
    }
    return {
        "database": {
            "host": "host",
            "port": 5432,
            "database": "name",
            "user": "user",
            "password": "",
        },
        "cache_scope": "user",
        "allow_private_hosts": False,
        "models": {step.value: model for step in LlmStep},
        "source_language": "eng",
        "target_language": "es-MX",
        "document_type": "document",
        "ocr_engine": "rapidocr",
        "ocr_quality": "medium",
        "pages": None,
        "no_cache": False,
        "render": None,
    }


class ConfigTest(unittest.TestCase):
    """No run uses the glossaries that the SDK shares."""

    def test_no_glossary(self) -> None:
        """One that is named or guessed could hold the terms of another user."""
        config = _config(_job())

        self.assertFalse(config.guess_series)
        self.assertIsNone(config.series)


def _event(
    kind: RunEventKind, step: RunStep | None = None, error_type: str | None = None
) -> RunEvent:
    return RunEvent(kind, step=step, error_type=error_type)


class ReporterTest(unittest.TestCase):
    """What the SDK's events become."""

    def setUp(self) -> None:
        """Write to memory."""
        self.output = StringIO()
        self.reporter = Reporter(self.output)

    def _written(self) -> list[UpdateJson]:
        return [json.loads(line) for line in self.output.getvalue().splitlines()]

    def test_events(self) -> None:
        """Each kind and step under the API's names."""
        for kind, type_ in (
            (RunEventKind.CACHE_HIT, "cache_hit"),
            (RunEventKind.STEP_STARTED, "step_started"),
            (RunEventKind.PAGE_COMPLETED, "page_completed"),
            (RunEventKind.STEP_COMPLETED, "step_completed"),
        ):
            with self.subTest(kind=kind):
                self.output.truncate(0)
                self.output.seek(0)
                step = None if kind is RunEventKind.CACHE_HIT else RunStep.RENDERING

                self.reporter.on_event(_event(kind, step))

                event = self._written()[0].get("event")
                if event is None:
                    self.fail("No event")
                self.assertEqual(
                    (event["type"], event["step"], event["error"]),
                    (type_, None if step is None else "rendering", None),
                )
        self.assertIsNone(self.reporter.step_error)

    def test_tokens(self) -> None:
        """What each purpose used so far, under the API's names."""
        self.reporter.on_event(_event(RunEventKind.STEP_STARTED, RunStep.OCR))
        self.reporter.on_event(
            RunEvent(
                RunEventKind.STEP_COMPLETED,
                step=RunStep.RENDERING,
                token_usage=tuple(
                    LlmUsage(purpose, 40, 30, 20, 15) for purpose in LlmPurpose
                ),
            )
        )

        started, completed = (update.get("event") for update in self._written())
        if started is None or completed is None:
            self.fail("No event")
        self.assertEqual(started["tokens"], [])
        self.assertEqual(
            completed["tokens"],
            [
                {
                    "step": step.value,
                    "prompt_tokens": 40,
                    "completion_tokens": 30,
                    "calls": 20,
                    "unreported_calls": 5,
                }
                for step in LlmStep
            ],
        )

    def test_start_of_the_run(self) -> None:
        """The server reports that itself."""
        ignored = set(RunEventKind) - set(translate_process._EVENT_TYPES)
        for kind in ignored:
            self.reporter.on_event(_event(kind))

        self.assertTrue(ignored)
        self.assertEqual(self.output.getvalue(), "")

    def test_failed_steps(self) -> None:
        """The error says which step, and if an OCR engine is missing."""
        missing = OcrEngineUnavailableError.__name__
        cases = (
            (RunStep.OCR, "ValueError", RunError.OCR_FAILED),
            (RunStep.OCR, missing, RunError.OCR_ENGINE_UNAVAILABLE),
            (RunStep.TRANSLATION, "ValueError", RunError.TRANSLATION_FAILED),
            (RunStep.RENDERING, "ValueError", RunError.RENDERING_FAILED),
        )
        for step, kind, error in cases:
            with self.subTest(step=step, kind=kind):
                self.reporter.on_event(_event(RunEventKind.STEP_FAILED, step, kind))

                self.assertEqual(
                    (self.reporter.step_error, self.reporter.step_error_kind),
                    (error, kind),
                )


class ModelConfigTest(unittest.TestCase):
    """Settings of the models and the database."""

    def test_models_and_options(self) -> None:
        """Every setting of the job reaches the SDK."""
        job = _job()
        job["models"] = {
            step.value: {
                "model": f"openai/{step.value}",
                "base_url": "https://llm.example.com",
                "verify_tls": False,
                "api_key": "key",
                "context_window_tokens": 100,
                "max_output_tokens": 10,
            }
            for step in LlmStep
        }
        job["ocr_engine"], job["pages"], job["no_cache"] = "llm_ocr", [1, 3], True

        config = _config(job)

        for name, model in (
            ("ocr", config.ocr.llm_ocr),
            ("translation", config.translation),
            ("layout", config.text2pdf.layout),
            ("font_selection", config.text2pdf.font_selection),
        ):
            with self.subTest(step=name):
                if model is None:
                    self.fail("No model")
                self.assertEqual(model.model, f"openai/{name}")
                self.assertEqual(
                    (model.api_base, model.verify_tls, model.follow_redirects),
                    ("https://llm.example.com", False, False),
                )
        self.assertEqual(config.pages, (1, 3))
        self.assertEqual((config.cache_scope, config.no_cache), ("user", True))

    def test_unused_ocr_model(self) -> None:
        """Left at its default, and a provider's own endpoint may redirect."""
        config = _config(_job())

        self.assertEqual(config.ocr.llm_ocr, LlmOcrConfig())
        layout = config.text2pdf.layout
        if layout is None:
            self.fail("No layout model")
        self.assertTrue(layout.follow_redirects)

    def test_database(self) -> None:
        """With a name that tells what connects."""
        config = translate_process.database_config(_job()["database"])

        self.assertEqual(
            (config.host, config.port, config.database, config.user),
            ("host", 5432, "name", "user"),
        )
        self.assertEqual(config.application_name, "translate_pdf_api run")


class ProcessTestCase(unittest.TestCase):
    """A process whose surroundings and SDK are replaced."""

    def setUp(self) -> None:
        """Keep what the process does to itself away from the tests."""
        self.output = StringIO()
        self.job = _job()
        self.stdin = Mock()
        self.stdin.buffer = BytesIO(json.dumps(self.job).encode() + b"\n%PDF-content")
        self.setrlimit = self._replace(resource, "setrlimit")
        self._replace(os, "dup", Mock(return_value=99))
        self.fdopen = self._replace(os, "fdopen", Mock(return_value=self.output))
        self.dup2 = self._replace(os, "dup2")
        self._replace(sys, "stdin", self.stdin)
        self.forwarder = self._replace(translate_process, "LogForwarder")
        self.guard = self._replace(translate_process, "ConnectionGuard").return_value
        self.guard.refused = False
        self.sdk = self._replace(translate_process, "TranslationSDK")
        result = self.sdk.return_value.translate.return_value
        result.cache_key, result.run_id, result.cache_hit = "ab", 5, False

    def _open_result(self, descriptor: int, file: StringIO | BytesIO) -> MagicMock:
        """Let the process find this file under a descriptor, and return its opener."""
        opened = MagicMock()
        opened.__enter__.return_value = file
        self.fdopen.side_effect = lambda number, *_, **__: (
            opened if number == descriptor else self.output
        )
        return opened

    def _replace(self, target: object, name: str, new: Mock | None = None) -> Mock:
        mock = Mock() if new is None else new
        replaced = patch.object(target, name, mock)
        replaced.start()
        self.addCleanup(replaced.stop)
        return mock

    def _written(self) -> list[UpdateJson]:
        return [json.loads(line) for line in self.output.getvalue().splitlines()]


class MainTest(ProcessTestCase):
    """The process from its job to its result."""

    def test_result(self) -> None:
        """Without core dumps, and with a fixed file name."""
        translate_process.main()

        self.assertEqual(
            self._written(),
            [{"result": {"cache_key": "ab", "sdk_run_id": 5, "cache_hit": False}}],
        )
        self.setrlimit.assert_called_once_with(resource.RLIMIT_CORE, (0, 0))
        self.dup2.assert_called_once_with(2, 1)
        self.fdopen.assert_called_once_with(99, "w", encoding="utf-8")
        self.forwarder.return_value.install.assert_called_once_with()
        self.guard.install.assert_called_once_with()
        call = self.sdk.return_value.translate.call_args
        self.assertEqual(call.args, (b"%PDF-content",))
        self.assertEqual(call.kwargs["file_name"], "document.pdf")

    def test_private_hosts_allowed(self) -> None:
        """No guard then."""
        self.job["allow_private_hosts"] = True
        self.stdin.buffer = BytesIO(json.dumps(self.job).encode() + b"\n")

        translate_process.main()

        self.guard.install.assert_not_called()

    def test_refused_url(self) -> None:
        """A URL the SDK does not accept."""
        self.sdk.side_effect = ValueError("secret url")

        translate_process.main()

        self.assertEqual(
            self._written(),
            [{"failure": {"error": "endpoint_not_allowed", "kind": "ValueError"}}],
        )

    def test_provider_failure(self) -> None:
        reporter = translate_process.Reporter(self.output)
        reporter.on_event(_event(RunEventKind.STEP_FAILED, RunStep.OCR, "APIError"))
        self.guard.refused = False
        translate_process.report_failure(
            reporter, self.guard, RuntimeError("secret"), RunError.INTERNAL_ERROR
        )
        self.assertIn("diagnostic", self._written()[-1]["failure"])
        self.assertNotIn("secret", self.output.getvalue())

    def test_failures(self) -> None:
        """Only the kind of an error is passed on."""
        translate = self.sdk.return_value.translate

        def failed_step(*_: object, **__: object) -> None:
            reporter_event = translate.call_args.kwargs["on_event"]
            reporter_event(
                _event(RunEventKind.STEP_FAILED, RunStep.OCR, "ReadError")
            )
            raise RuntimeError("secret")

        cases = (
            (RuntimeError("secret"), False, ("internal_error", "RuntimeError")),
            (RuntimeError("secret"), True, ("endpoint_not_allowed", "RuntimeError")),
            (failed_step, False, ("ocr_failed", "ReadError")),
        )
        for failure, refused, expected in cases:
            with self.subTest(expected=expected):
                translate.side_effect = failure
                self.guard.refused = refused
                self.stdin.buffer = BytesIO(json.dumps(self.job).encode() + b"\n")
                self.output.truncate(0)
                self.output.seek(0)

                with self.assertRaises(SystemExit) as caught:
                    translate_process.main()

                self.assertEqual(caught.exception.code, 1)
                self.assertEqual(
                    self._written()[-1],
                    {"failure": {"error": expected[0], "kind": expected[1]}},
                )
                self.assertNotIn("secret", self.output.getvalue())

    def test_worker_gone(self) -> None:
        """Nobody waits for the result."""
        self.sdk.return_value.translate.side_effect = BrokenPipeError

        with self.assertRaises(SystemExit) as caught:
            translate_process.main()

        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(self.output.getvalue(), "")

    def test_as_a_script(self) -> None:
        """``python -m`` runs a job."""
        with (
            patch.object(connection_guard, "ConnectionGuard"),
            patch.object(log_forwarder, "LogForwarder"),
            patch.object(v1, "TranslationSDK", self.sdk),
        ):
            run_as_script(translate_process.__name__)

        self.assertIn("result", self._written()[0])


class RenderTest(ProcessTestCase):
    """The process that renders a completed run's pages again."""

    def setUp(self) -> None:
        """A job to render page 2 with one edit, and an open file for the PDF."""
        super().setUp()
        self.result = BytesIO()
        self.opened = self._open_result(7, self.result)
        self.run_id = uuid7()
        self.blocks = [
            TextBlock(2, 0, "Hello", "Hola", 1.0, 2.0, 3.0, 4.0),
            TextBlock(2, 1, "Bye", "Adiós", 1.0, 9.0, 3.0, 4.0),
        ]
        edited = machine_block(self.blocks[1]).id_in(self.run_id)
        added = uuid7()
        self.render: RenderJson = {
            "run_id": str(self.run_id),
            "cache_key": "ab",
            "pages": [2],
            "edits": {
                str(edited): block_edit_to_json(BlockEdit("Chao", show_original=True)),
                str(uuid7()): block_edit_to_json(BlockEdit("stale")),
                str(added): block_edit_to_json(
                    BlockEdit(
                        "Note",
                        BoundingBox(7, 8, 9, 10),
                        False,
                        "#FF0000",
                        0.2,
                        0.3,
                        added_page=2,
                        font_size=16.5,
                    )
                ),
            },
            "base_size": 8,
            "result": 7,
        }
        self.sdk.return_value.load_text_blocks.return_value = self.blocks
        rendered = self.sdk.return_value.render_pdf.return_value
        rendered.content, rendered.page_count = b"%PDF-new", 3
        self._send(b"%PDF-old")

    def _send(self, base: bytes) -> None:
        self.job["render"] = self.render | {"base_size": len(base)}
        self.stdin.buffer = BytesIO(
            json.dumps(self.job).encode() + b"\n" + base + b"%PDF-content"
        )

    def test_rendered(self) -> None:
        """Only edits of blocks read the same way, and the PDF goes to the open file."""
        translate_process.main()

        self.assertEqual(self._written(), [{"rendered": {"page_count": 3}}])
        self.assertEqual(self.result.getvalue(), b"%PDF-new")
        self.fdopen.assert_called_with(7, "wb")
        self.opened.__exit__.assert_called_once_with(None, None, None)
        self.sdk.return_value.translate.assert_not_called()
        self.sdk.return_value.load_text_blocks.assert_called_once_with("ab")
        call = self.sdk.return_value.render_pdf.call_args
        self.assertEqual(
            call.args,
            (
                b"%PDF-content",
                "ab",
                [
                    TextEdit(2, 1, "Bye", "Chao", show_original=True),
                    TextEdit(
                        2,
                        None,
                        "",
                        "Note",
                        bbox=(7, 8, 9, 10),
                        background_enabled=False,
                        background_color="#FF0000",
                        background_opacity=0.2,
                        text_opacity=0.3,
                        font_size=16.5,
                    ),
                ],
            ),
        )
        self.assertEqual(
            (call.kwargs["pages"], call.kwargs["base_pdf"], call.kwargs["file_name"]),
            ((2,), b"%PDF-old", "document.pdf"),
        )

    def test_every_page_without_a_previous_pdf(self) -> None:
        """No pages and no bytes before the file."""
        self.render["pages"] = None
        self._send(b"")

        translate_process.main()

        call = self.sdk.return_value.render_pdf.call_args
        self.assertEqual((call.kwargs["pages"], call.kwargs["base_pdf"]), (None, None))

    def test_gone(self) -> None:
        """Without the stored PDF, the rendering fails."""
        self.sdk.return_value.load_text_blocks.return_value = None

        with self.assertRaises(SystemExit) as caught:
            translate_process.main()

        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(
            self._written(),
            [{"failure": {"error": "rendering_failed", "kind": "LookupError"}}],
        )

    def test_worker_gone(self) -> None:
        """Nobody waits for the PDF."""
        self.sdk.return_value.render_pdf.side_effect = BrokenPipeError

        with self.assertRaises(SystemExit) as caught:
            translate_process.main()

        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(self.output.getvalue(), "")
