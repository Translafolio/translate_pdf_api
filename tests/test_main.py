"""Entry points, and everything put together."""

import asyncio
import base64
import logging
import os
import signal
import tempfile
import unittest
from datetime import UTC
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import uvicorn
from fastapi import FastAPI

from translate_pdf_api import main
from translate_pdf_api.adapters.inbound.http.app import create_app
from translate_pdf_api.adapters.inbound.worker.run_worker import RunWorker
from translate_pdf_api.adapters.outbound.translate_pdf import sandbox
from translate_pdf_api.config import Config, ConfigurationError, load_config
from translate_pdf_api.domain.tools import MergePdfs, ToolRequest

from .support.database import empty_database
from .support.pdfs import read_pages, write_pdf
from .support.scripts import run_as_script

_SERVERS = "TEST_DB_PORT" in os.environ and "TEST_BROKER_PORT" in os.environ


def _config() -> Config:
    """Settings that lead to the test servers."""
    return load_config(
        {
            "DB_PORT": os.environ.get("TEST_DB_PORT", ""),
            "POSTGRES_DB": os.environ.get("TEST_DB_NAME", "db"),
            "APP_USER": os.environ.get("TEST_DB_USER", "user"),
            "APP_PASSWORD": os.environ.get("TEST_DB_PASSWORD", "password"),
            "SDK_USER": os.environ.get("TEST_DB_SDK_USER", "sdk"),
            "SDK_PASSWORD": os.environ.get("TEST_DB_SDK_PASSWORD", "password"),
            "RABBITMQ_PORT": os.environ.get("TEST_BROKER_PORT", ""),
            "RABBITMQ_USER": os.environ.get("TEST_BROKER_USER", "user"),
            "RABBITMQ_PASSWORD": os.environ.get("TEST_BROKER_PASSWORD", "password"),
            "CREDENTIALS_KEY": base64.b64encode(b"k" * 32).decode(),
            "PATH": os.environ["PATH"],
        }
    )


class StartTest(unittest.TestCase):
    """What both entry points do first."""

    def setUp(self) -> None:
        """Keep the logging of the tests as it is."""
        self.configure = self._replace(main, "configure_logging")
        self.load = self._replace(main, "load_config", Mock(return_value=_config()))
        self.landlock = self._replace(main, "landlock_version", Mock(return_value=6))

    def _replace(self, target: object, name: str, new: Mock | None = None) -> Mock:
        mock = Mock() if new is None else new
        replaced = patch.object(target, name, mock)
        replaced.start()
        self.addCleanup(replaced.stop)
        return mock

    def test_api(self) -> None:
        """Without the server's name, and with a time limit to stop."""
        run = self._replace(uvicorn, "run")

        main.main()

        self.configure.assert_called_once_with()
        app = run.call_args.args[0]
        self.assertIsInstance(app, FastAPI)
        self.assertEqual(
            run.call_args.kwargs,
            {
                "host": "127.0.0.1",
                "port": 8000,
                "log_config": None,
                "server_header": False,
                "timeout_graceful_shutdown": 5,
            },
        )

    def test_api_lifespan(self) -> None:
        """The app is served with its services."""
        run = self._replace(uvicorn, "run")
        serve = self._replace(main, "_serve")
        create = self._replace(main, "create_app", Mock(wraps=create_app))

        main.main()
        app = FastAPI()
        create.call_args.args[0](app)

        serve.assert_called_once_with(app, self.load.return_value)
        run.assert_called_once()

    def test_worker(self) -> None:
        """In a temporary directory of its own."""
        directories: list[str] = []

        async def work(_: Config) -> None:
            directories.append(tempfile.gettempdir())

        with patch.object(main, "_work", work):
            main.run_worker()

        self.assertIn("translate-pdf-api-", directories[0])

    def test_bad_configuration(self) -> None:
        """The process ends with the name of the variable."""
        self.load.side_effect = ConfigurationError("APP_USER is required")

        with self.assertRaises(SystemExit) as caught:
            main.run_worker()

        self.assertEqual(
            caught.exception.code, "Configuration error: APP_USER is required"
        )

    def test_without_landlock(self) -> None:
        """A warning, and it starts anyway."""
        self.landlock.return_value = 0
        self._replace(uvicorn, "run")

        with self.assertLogs(main.logger, "WARNING"):
            main.main()

    def test_as_a_script(self) -> None:
        """Running the module does nothing on its own."""
        with patch.object(sandbox, "landlock_version") as version:
            run_as_script(main.__name__)

        version.assert_not_called()


class HelperTest(unittest.IsolatedAsyncioTestCase):
    """Small parts of the wiring."""

    def test_now(self) -> None:
        """The clock is in UTC."""
        self.assertEqual(main._now().tzinfo, UTC)

    async def test_cancel_all_only_once(self) -> None:
        """A second cancellation would interrupt the cleanup."""
        task = asyncio.create_task(asyncio.sleep(10))

        main._cancel_all((task,))
        main._cancel_all((task,))

        self.assertEqual(task.cancelling(), 1)
        await asyncio.wait({task})


@unittest.skipUnless(_SERVERS, "needs a test database and RabbitMQ")
class ServeTest(unittest.IsolatedAsyncioTestCase):
    """The API's services, on the real servers."""

    async def test_lifespan(self) -> None:
        """Healthy, and usable from sign-up to upload and tools."""
        empty_database()
        app = FastAPI()

        with patch.dict(os.environ):
            async with asyncio.timeout(60), main._serve(app, _config()):
                services = app.state.services
                self.assertTrue(services.is_healthy())
                self.assertGreater(len(services.glossary.languages()), 0)
                user = await asyncio.to_thread(
                    services.accounts.sign_up,
                    "name",
                    "a@example.com",
                    "a long password",
                )
                with tempfile.TemporaryDirectory() as directory:
                    path = write_pdf(Path(directory) / "a.pdf", pages=2)
                    file, is_new = await services.files.upload(user.id, "a.pdf", path)
                    request = ToolRequest(MergePdfs(), (file.id, None))
                    merged = Path(directory) / "merged.pdf"
                    with merged.open("wb") as result:
                        await services.tools.run(user.id, request, [path], result)
                    self.assertEqual(len(read_pages(merged)), 4)
                self.assertEqual((file.page_count, is_new), (2, True))
                self.assertEqual(services.max_upload_bytes, 50 * 1024 * 1024)
                self.assertEqual(os.environ["LITELLM_LOCAL_MODEL_COST_MAP"], "True")


@unittest.skipUnless(_SERVERS, "needs a test database and RabbitMQ")
class WorkTest(unittest.IsolatedAsyncioTestCase):
    """The worker's loop, on the real servers."""

    async def _stop_with(self, number: signal.Signals) -> None:
        """Run a worker until it is ready, then send this process a signal."""
        # One event loop for each signal: a worker shuts down the loop's threads.
        with self.assertLogs(level=logging.INFO) as logs:
            work = asyncio.create_task(main._work(_config()))
            async with asyncio.timeout(30):
                while not any("Worker ready" in line for line in logs.output):
                    await asyncio.sleep(0.01)
                os.kill(os.getpid(), number)
                await work

    async def test_stops_on_interrupt(self) -> None:
        """Both tasks are canceled, and the worker ends quietly."""
        await self._stop_with(signal.SIGINT)

    async def test_stops_on_termination(self) -> None:
        """As Docker stops a container."""
        await self._stop_with(signal.SIGTERM)

    async def test_crash(self) -> None:
        """A task that ends on its own takes the worker down with its error."""
        with (
            patch.object(RunWorker, "run", AsyncMock(side_effect=KeyError)),
            self.assertRaises(KeyError),
        ):
            async with asyncio.timeout(30):
                await main._work(_config())
