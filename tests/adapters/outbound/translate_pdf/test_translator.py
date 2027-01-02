"""Translations in child processes."""

import asyncio
import json
import logging
import os
import sys
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from contextlib import aclosing, contextmanager
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid7

from translate_pdf_api.adapters.outbound.translate_pdf import sandbox, translator
from translate_pdf_api.adapters.outbound.translate_pdf.messages import (
    DatabaseJson,
    UpdateJson,
)
from translate_pdf_api.adapters.outbound.translate_pdf.translator import (
    ProcessTranslator,
)
from translate_pdf_api.application.ports import (
    ExtractionFinished,
    ModelAccess,
    RenderFinished,
    RenderInput,
    TranslationFailed,
    TranslationFinished,
    Translator,
)
from translate_pdf_api.domain.llm import LlmProvider, LlmStep
from translate_pdf_api.domain.run import (
    DocumentType,
    EventDetails,
    OcrEngine,
    OcrQuality,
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
from translate_pdf_api.domain.token_usage import StepTokens, TokenCounts

from ....support.broker import until
from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase
from ....support.pdfs import new_document, write_pdf

_DATABASE: DatabaseJson = {
    "host": "host",
    "port": 1,
    "database": "name",
    "user": "user",
    "password": "password",
}
_MODEL = ModelAccess(
    "openai/model", None, True, "secret-key", 10, 5, LlmProvider.OPENAI, "model"
)
_MODELS = {step: _MODEL for step in LlmStep}
_RESULT: UpdateJson = {
    "result": {"cache_key": "ab", "sdk_run_id": None, "cache_hit": True}
}


@contextmanager
def _child(script: str) -> Iterator[list[asyncio.subprocess.Process]]:
    """Start a script instead of the translation module, which has to be isolated."""
    start = asyncio.create_subprocess_exec
    started: list[asyncio.subprocess.Process] = []

    async def replaced(
        *command: str,
        stdin: int,
        stdout: int,
        stderr: int | None = None,
        env: Mapping[str, str],
        cwd: str,
        pass_fds: tuple[int, ...] = (),
        start_new_session: bool = False,
    ) -> asyncio.subprocess.Process:
        if command[:4] != (sys.executable, "-I", "-m", sandbox.__name__):
            raise AssertionError(f"Not started through the sandbox: {command}")
        process = await start(
            sys.executable,
            "-c",
            script,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            env=env,
            cwd=cwd,
            pass_fds=pass_fds,
            start_new_session=start_new_session,
        )
        started.append(process)
        return process

    with patch.object(asyncio, "create_subprocess_exec", replaced):
        yield started


def _writing(*updates: UpdateJson) -> str:
    """A script that reads its input and writes these lines."""
    lines = "".join(json.dumps(update) + "\n" for update in updates)
    return (
        "import sys; sys.stdin.buffer.read(); "
        f"sys.stdout.write({lines!r}); sys.stdout.flush()"
    )


class ProcessTranslatorTest(unittest.IsolatedAsyncioTestCase):
    """Children that stand in for the SDK."""

    def setUp(self) -> None:
        """A translator with an almost empty environment."""
        self.translator = ProcessTranslator(
            _DATABASE, {"PATH": os.environ["PATH"]}, allow_private_hosts=False
        )
        self.user_id = uuid7()

    async def _translate(
        self, content: bytes = b"%PDF"
    ) -> list[EventDetails | TranslationFinished]:
        updates = self.translator.translate(
            self.user_id, content, RunOptions("eng", "es-MX"), _MODELS
        )
        found: list[EventDetails | TranslationFinished] = []
        async with asyncio.timeout(30):
            async for update in updates:
                found.append(update)
                if isinstance(update, TranslationFinished):
                    break
        await updates.aclose()
        return found

    async def test_job_and_updates(self) -> None:
        """The job and the PDF come through the pipe; updates come back."""
        script = """
import json, os, sys
job = json.loads(sys.stdin.buffer.readline())
content = sys.stdin.buffer.read()
pages = len(content)
tokens = {"step": "ocr", "prompt_tokens": 5, "completion_tokens": 4, "calls": 3,
    "unreported_calls": 2}
print(json.dumps({"event": {"type": "page_completed", "step": "ocr", "page": pages,
    "completed_pages": 1, "cached_pages": 0, "total_pages": 1, "error": None,
    "tokens": [tokens]}}))
safe = "secret-key" not in str(sys.argv) + str(dict(os.environ))
scoped = os.environ["HOME"] == os.environ["TMPDIR"] == os.getcwd()
local = os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
local = local and os.environ["LITELLM_MODE"] == "PRODUCTION"
group = os.getpgrp() == os.getpid()
print(json.dumps({"result": {"cache_key": job["models"]["ocr"]["api_key"].encode().hex(),
    "sdk_run_id": 3, "cache_hit": safe and scoped and local and group}}))
"""
        with _child(script):
            updates = await self._translate(b"%PDF-content")

        self.assertEqual(
            updates,
            [
                EventDetails(
                    RunEventType.PAGE_COMPLETED,
                    RunStepName.OCR,
                    12,
                    1,
                    0,
                    1,
                    tokens_so_far=(StepTokens(LlmStep.OCR, TokenCounts(5, 4, 3, 2)),),
                ),
                TranslationFinished(b"secret-key", 3, True),
            ],
        )

    async def test_job(self) -> None:
        """Every option and model."""
        options = RunOptions(
            "jpn",
            "es",
            DocumentType.DOCUMENT,
            OcrEngine.PYMUPDF,
            OcrQuality.HIGH,
            (2,),
            True,
        )

        job = self.translator._job(
            self.user_id, options, {LlmStep.OCR: _MODEL}, None
        )

        self.assertEqual(
            job,
            {
                "database": _DATABASE,
                "cache_scope": str(self.user_id),
                "allow_private_hosts": False,
                "models": {
                    "ocr": {
                        "model": "openai/model",
                        "base_url": None,
                        "verify_tls": True,
                        "api_key": "secret-key",
                        "context_window_tokens": 10,
                        "max_output_tokens": 5,
                    }
                },
                "source_language": "jpn",
                "target_language": "es",
                "document_type": "document",
                "ocr_engine": "pymupdf",
                "ocr_quality": "high",
                "pages": [2],
                "no_cache": True,
                "render": None,
            },
        )
        self.assertIsNone(
            self.translator._job(self.user_id, RunOptions("a", "b"), {}, None)[
                "pages"
            ]
        )

    async def _render(
        self, work: RenderInput
    ) -> list[EventDetails | RenderFinished]:
        updates = self.translator.render(
            self.user_id, b"%PDF-source", RunOptions("eng", "es-MX"), _MODELS, work
        )
        found: list[EventDetails | RenderFinished] = []
        async with asyncio.timeout(30), aclosing(updates):
            async for update in updates:
                found.append(update)
                if isinstance(update, RenderFinished):
                    break
        return found

    async def test_render(self) -> None:
        """The job, the PDF rendered before and the file go in; the new PDF comes out.

        Only through the open file: a path could be a link to any other one.
        """
        block_id = uuid7()
        work = RenderInput(
            uuid7(),
            b"\x01\x02",
            (2, 3),
            {block_id: BlockEdit("mine", font_size=16.5, show_original=False)},
            b"%PDF-old",
        )
        script = f"""
import json, os, sys
job = json.loads(sys.stdin.buffer.readline())
render = job["render"]
result = os.fdopen(render.pop("result"), "wb")
base = sys.stdin.buffer.read(render["base_size"])
source = sys.stdin.buffer.read()
edit = {{"translated_text": "mine", "bbox": None, "background_enabled": None,
    "background_color": None, "background_opacity": None, "text_opacity": None,
    "added_page": None, "font_size": 16.5, "show_original": False}}
expected = {{"run_id": {str(work.run_id)!r}, "cache_key": "0102", "pages": [2, 3],
    "edits": {{{str(block_id)!r}: edit}}, "base_size": 8}}
right = render == expected and base == b"%PDF-old" and source == b"%PDF-source"
print(json.dumps({{"event": {{"type": "step_started", "step": "rendering", "page": None,
    "completed_pages": None, "cached_pages": None, "total_pages": 2, "error": None,
    "tokens": []}}}}))
with result:
    result.write(b"%PDF-new" if right else b"wrong")
# What a PDF that took over the process would do to read files of the worker.
os.symlink("/proc/self/environ", "rendered.pdf")
print(json.dumps({{"rendered": {{"page_count": 3}}}}))
"""
        with _child(script):
            updates = await self._render(work)

        self.assertEqual(
            updates,
            [
                EventDetails(
                    RunEventType.STEP_STARTED, RunStepName.RENDERING, total_pages=2
                ),
                RenderFinished(b"%PDF-new"),
            ],
        )

    async def test_render_without_a_previous_pdf(self) -> None:
        """Every page, and no bytes before the file."""
        work = RenderInput(uuid7(), b"\xff", None, {}, None)
        script = """
import json, os, sys
render = json.loads(sys.stdin.buffer.readline())["render"]
right = render["pages"] is None and render["base_size"] == 0
right = right and sys.stdin.buffer.read() == b"%PDF-source"
with os.fdopen(render["result"], "wb") as result:
    result.write(b"%PDF-all" if right else b"wrong")
print(json.dumps({"rendered": {"page_count": 1}}))
"""
        with _child(script):
            self.assertEqual(await self._render(work), [RenderFinished(b"%PDF-all")])

    async def test_render_failure(self) -> None:
        """The error of the child."""
        failure: UpdateJson = {
            "failure": {"error": "rendering_failed", "kind": "ValueError"}
        }
        work = RenderInput(uuid7(), b"\xff", None, {}, None)

        with _child(_writing(failure)), self.assertLogs(
            translator.logger, "WARNING"
        ), self.assertRaises(TranslationFailed) as caught:
            await self._render(work)

        self.assertEqual(caught.exception.error, RunError.RENDERING_FAILED)
        self.assertIsNone(caught.exception.cause)

    async def test_render_failure_of_the_provider(self) -> None:
        """With what its error means."""
        failure: UpdateJson = {
            "failure": {"error": "rendering_failed", "kind": "RateLimitError"}
        }
        work = RenderInput(uuid7(), b"\xff", None, {}, None)

        with _child(_writing(failure)), self.assertLogs(
            translator.logger, "WARNING"
        ), self.assertRaises(TranslationFailed) as caught:
            await self._render(work)

        self.assertEqual(
            (caught.exception.error, caught.exception.cause),
            (RunError.RENDERING_FAILED, RunErrorCause.RATE_LIMITED),
        )

    async def _extract(
        self,
        options: TextExtractionOptions,
        model: ModelAccess | None = None,
    ) -> list[EventDetails | ExtractionFinished]:
        updates = self.translator.extract_text(
            self.user_id, b"%PDF-source", options, model
        )
        found: list[EventDetails | ExtractionFinished] = []
        async with asyncio.timeout(30), aclosing(updates):
            async for update in updates:
                found.append(update)
                if isinstance(update, ExtractionFinished):
                    break
        return found

    async def test_extract_text(self) -> None:
        """The job and the PDF go in; progress and the text of a file come out."""
        options = TextExtractionOptions(
            "jpn", DocumentType.MANGA, OcrEngine.LLM_OCR, OcrQuality.HIGH, (2,), True
        )
        expected = {
            "database": _DATABASE,
            "cache_scope": str(self.user_id),
            "allow_private_hosts": False,
            "ocr_model": {
                "model": "openai/model",
                "base_url": None,
                "verify_tls": True,
                "api_key": "secret-key",
                "context_window_tokens": 10,
                "max_output_tokens": 5,
            },
            "language": "jpn",
            "document_type": "manga",
            "ocr_engine": "llm_ocr",
            "ocr_quality": "high",
            "pages": [2],
            "no_cache": True,
        }
        event: UpdateJson = {
            "event": {
                "type": "step_started",
                "step": "ocr",
                "page": None,
                "completed_pages": None,
                "cached_pages": None,
                "total_pages": 1,
                "error": None,
                "tokens": [],
            }
        }
        script = f"""
import json, os, sys
job = json.loads(sys.stdin.buffer.readline())
result = os.fdopen(job.pop("result"), "w")
right = job == {expected!r} and sys.stdin.buffer.read() == b"%PDF-source"
print({json.dumps(event)!r})
with result:
    json.dump([{{"page": 2, "text": "a\\0b" if right else "wrong"}}], result)
os.symlink("/proc/self/environ", "extracted.json")
print(json.dumps({{"extracted": {{"sdk_run_id": 3, "cache_hit": True}}}}))
"""
        with _child(script):
            updates = await self._extract(options, _MODEL)

        self.assertEqual(
            updates,
            [
                EventDetails(RunEventType.STEP_STARTED, RunStepName.OCR, total_pages=1),
                ExtractionFinished((ExtractedPage(2, "a\0b"),), 3, True),
            ],
        )

    async def test_extract_text_without_a_model(self) -> None:
        """Every page, and no settings that nothing uses."""
        script = """
import json, os, sys
job = json.loads(sys.stdin.buffer.readline())
right = job["ocr_model"] is None and job["pages"] is None
with os.fdopen(job["result"], "w") as result:
    result.write("[]")
print(json.dumps({"extracted": {"sdk_run_id": 3, "cache_hit": right}}))
"""
        with _child(script):
            updates = await self._extract(TextExtractionOptions("eng"))

        self.assertEqual(updates, [ExtractionFinished((), 3, True)])

    async def test_extract_text_failure(self) -> None:
        """What the error of the provider means."""
        failure: UpdateJson = {
            "failure": {"error": "ocr_failed", "kind": "RateLimitError"}
        }

        with _child(_writing(failure)), self.assertLogs(
            translator.logger, "WARNING"
        ), self.assertRaises(TranslationFailed) as caught:
            await self._extract(TextExtractionOptions("eng"))

        self.assertEqual(
            (caught.exception.error, caught.exception.cause),
            (RunError.OCR_FAILED, RunErrorCause.RATE_LIMITED),
        )

    async def test_log_lines(self) -> None:
        """The SDK's lines appear in the worker's log."""
        log: UpdateJson = {
            "log": {"logger": "translate_pdf.x", "level": 30, "message": "slow %s"}
        }

        with _child(_writing(log, _RESULT)), self.assertLogs(
            "translate_pdf.x", "WARNING"
        ) as logs:
            await self._translate()

        self.assertEqual(logs.records[0].getMessage(), "slow %s")

    async def test_failure(self) -> None:
        """The error of the child, with its kind only in the log."""
        failure: UpdateJson = {
            "failure": {"error": "ocr_failed", "kind": "ReadError"}
        }

        with _child(_writing(failure)), self.assertLogs(
            translator.logger, "WARNING"
        ), self.assertRaises(TranslationFailed) as caught:
            await self._translate()

        self.assertEqual(caught.exception.error, RunError.OCR_FAILED)
        self.assertIsNone(caught.exception.cause)

    async def test_failure_of_the_provider(self) -> None:
        """What it means, but only where a step called a model."""
        cases = (
            ("translation_failed", RunErrorCause.PROVIDER_AUTH_FAILED),
            ("endpoint_not_allowed", None),
        )
        for error, cause in cases:
            failure: UpdateJson = {
                "failure": {"error": error, "kind": "AuthenticationError"}
            }
            with self.subTest(error=error):
                with _child(_writing(failure)), self.assertLogs(
                    translator.logger, "WARNING"
                ), self.assertRaises(TranslationFailed) as caught:
                    await self._translate()

                self.assertEqual(
                    (caught.exception.error, caught.exception.cause),
                    (RunError(error), cause),
                )

    async def test_died(self) -> None:
        """Without a result, also before it read the job."""
        for content in (b"%PDF", b"%PDF" * 1_000_000):
            with self.subTest(size=len(content)):
                with _child("raise SystemExit(7)"), self.assertLogs(
                    translator.logger, "WARNING"
                ), self.assertRaises(TranslationFailed) as caught:
                    await self._translate(content)
                self.assertEqual(caught.exception.error, RunError.INTERNAL_ERROR)

    async def test_stopping_kills_the_whole_group(self) -> None:
        """Also processes that the SDK started."""
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "pid"
            script = (
                "import subprocess, sys, time; "
                "child = subprocess.Popen([sys.executable, '-c', "
                "'import time; time.sleep(60)']); "
                f"open({str(marker)!r}, 'w').write(str(child.pid)); time.sleep(60)"
            )
            with _child(script) as started:
                task = asyncio.create_task(self._translate())
                # The child may write this before its start is reported here.
                await until(
                    lambda: bool(started)
                    and marker.exists()
                    and bool(marker.read_text())
                )
                grandchild = int(marker.read_text())
                task.cancel()
                await asyncio.wait({task})

            self.assertIsNotNone(started[0].returncode)
            status = Path(f"/proc/{grandchild}/status")
            await until(
                lambda: not status.exists() or "\tZ" in status.read_text()
            )


class PipeTest(unittest.IsolatedAsyncioTestCase):
    """Cases that real processes rarely show."""

    async def test_without_a_pipe(self) -> None:
        """Nothing to send."""
        await translator._send(Mock(stdin=None), b"job")

    async def test_closed_pipe(self) -> None:
        """Reading the output reports it."""
        process = Mock()
        process.stdin.writelines.side_effect = BrokenPipeError

        await translator._send(process, b"job")

        process.stdin.close.assert_not_called()

    async def test_group_already_gone(self) -> None:
        """Nothing to kill."""
        with patch.object(os, "killpg", side_effect=ProcessLookupError):
            translator._kill_group(1)

    async def test_without_output(self) -> None:
        """Counts as a process that died."""

        async def wait() -> int:
            return 1

        process = Mock(stdin=None, stdout=None, pid=1, wait=wait)

        async def start(*_: str, **__: object) -> Mock:
            return process

        updates = ProcessTranslator(
            _DATABASE, {}, allow_private_hosts=False
        ).translate(uuid7(), b"", RunOptions("a", "b"), {})
        with (
            patch.object(asyncio, "create_subprocess_exec", start),
            patch.object(os, "killpg"),
            self.assertLogs(translator.logger, logging.WARNING),
            self.assertRaises(TranslationFailed),
        ):
            await anext(updates)


class RealChildTest(DatabaseTestCase):
    """The real processes, without any model to call."""

    def _translator(self) -> ProcessTranslator:
        sdk_user: DatabaseJson = {
            "host": "127.0.0.1",
            "port": int(os.environ["TEST_DB_PORT"]),
            "database": os.environ["TEST_DB_NAME"],
            "user": os.environ["TEST_DB_SDK_USER"],
            "password": os.environ["TEST_DB_SDK_PASSWORD"],
        }
        environment = {
            name: os.environ[name]
            for name in ("PATH", "TESSDATA_PREFIX", "SSL_CERT_FILE")
            if name in os.environ
        }
        return ProcessTranslator(sdk_user, environment, allow_private_hosts=False)

    def test_text_extraction(self) -> None:
        """The text of the chosen pages, first read and then from the cache."""
        child = self._translator()
        user_id = uuid7()
        options = TextExtractionOptions(
            "eng", ocr_engine=OcrEngine.PYMUPDF, pages=(2, 3)
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "text.pdf"
            with new_document() as document:
                for text in ("First page", "Second page"):
                    document.new_page().insert_text((72, 72), text)
                document.new_page()
                document.save(path)
            content = path.read_bytes()

        async def extract() -> list[EventDetails | ExtractionFinished]:
            updates = child.extract_text(user_id, content, options, None)
            found: list[EventDetails | ExtractionFinished] = []
            try:
                async with asyncio.timeout(120), aclosing(updates):
                    async for update in updates:
                        found.append(update)
                        if isinstance(update, ExtractionFinished):
                            break
            except TranslationFailed as failure:
                self.fail(f"The extraction failed: {failure.error}")
            return found

        for cache_hit in (False, True):
            with self.subTest(cache_hit=cache_hit):
                *events, finished = asyncio.run(extract())

                if not isinstance(finished, ExtractionFinished):
                    self.fail("No text")
                self.assertEqual(
                    [(page.page, page.text.strip()) for page in finished.pages],
                    [(2, "Second page"), (3, "")],
                )
                self.assertEqual(finished.cache_hit, cache_hit)
                self.assertEqual(
                    {event.step for event in events if isinstance(event, EventDetails)},
                    {RunStepName.OCR},
                )
        self.assertEqual(
            self.value("SELECT DISTINCT cache_scope FROM public.documents"),
            str(user_id),
        )
        self.assertEqual(self.value("SELECT count(*) FROM public.text2pdf_cache"), 0)

    def test_blank_page(self) -> None:
        """The SDK runs isolated and stores a PDF for the user's scope."""
        child = self._translator()
        with tempfile.TemporaryDirectory() as directory:
            content = write_pdf(Path(directory) / "blank.pdf").read_bytes()

        model = ModelAccess(
            "openai/model",
            None,
            True,
            "unused",
            None,
            None,
            LlmProvider.OPENAI,
            "model",
        )
        models = {step: model for step in LlmStep}

        async def translate() -> TranslationFinished | None:
            updates = child.translate(
                uuid7(), content, RunOptions("eng", "es-MX"), models
            )
            try:
                async with asyncio.timeout(120), aclosing(updates):
                    async for update in updates:
                        if isinstance(update, TranslationFinished):
                            # The caller stops here, as the executor does.
                            return update
            except TranslationFailed as failure:
                self.fail(f"The translation failed: {failure.error}")
            return None

        finished = asyncio.run(translate())

        if finished is None:
            self.fail("No result")
        self.assertFalse(finished.cache_hit)
        self.assertEqual(
            self.value("SELECT cache_scope IS NOT NULL FROM public.documents"), True
        )


class TranslatorPortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(ProcessTranslator, Translator)
