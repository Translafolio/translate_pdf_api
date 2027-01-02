"""The application with every use case replaced."""

import asyncio
import unittest
from unittest.mock import Mock, create_autospec
from uuid import uuid7

from fastapi.testclient import TestClient
from httpx2 import Response

from translate_pdf_api.adapters.inbound.http.app import create_app
from translate_pdf_api.adapters.inbound.http.services import Services, SessionCookie
from translate_pdf_api.adapters.inbound.http.spool import Spool
from translate_pdf_api.application.accounts import Accounts
from translate_pdf_api.application.editing import TextEditing
from translate_pdf_api.application.files import Files
from translate_pdf_api.application.folders import Folders
from translate_pdf_api.application.languages import Languages
from translate_pdf_api.application.live import LiveRuns
from translate_pdf_api.application.llm import LlmConfiguration
from translate_pdf_api.application.password_recovery import PasswordRecovery
from translate_pdf_api.application.runs import Runs
from translate_pdf_api.application.text_extractions import TextExtractions
from translate_pdf_api.application.token_usage import TokenUsageReport
from translate_pdf_api.application.tools import Tools
from translate_pdf_api.domain.user import Session

from .factories import NOW

MAX_UPLOAD_BYTES = 1024 * 1024
AUTHORIZATION = {"Authorization": "Bearer token"}


class ApiTestCase(unittest.TestCase):
    """A client of an app whose user is signed in with the token "token"."""

    def setUp(self) -> None:
        """Create the app with mocked use cases."""
        self.session = Session(uuid7(), b"hash", NOW)
        self.accounts: Mock = create_autospec(Accounts, instance=True)
        self.password_recovery: Mock = create_autospec(PasswordRecovery, instance=True)
        self.accounts.authenticate.return_value = self.session
        self.llm: Mock = create_autospec(LlmConfiguration, instance=True)
        self.files: Mock = create_autospec(Files, instance=True)
        self.folders: Mock = create_autospec(Folders, instance=True)
        self.runs: Mock = create_autospec(Runs, instance=True)
        self.token_usage: Mock = create_autospec(TokenUsageReport, instance=True)
        self.live: Mock = create_autospec(LiveRuns, instance=True)
        self.languages: Mock = create_autospec(Languages, instance=True)
        self.editing: Mock = create_autospec(TextEditing, instance=True)
        self.text_extractions: Mock = create_autospec(TextExtractions, instance=True)
        self.tools: Mock = create_autospec(Tools, instance=True)
        self.is_healthy = Mock(return_value=True)
        self.app = create_app()
        self.app.state.services = Services(
            accounts=self.accounts,
            password_recovery=self.password_recovery,
            llm=self.llm,
            files=self.files,
            folders=self.folders,
            runs=self.runs,
            token_usage=self.token_usage,
            live=self.live,
            languages=self.languages,
            editing=self.editing,
            text_extractions=self.text_extractions,
            tools=self.tools,
            is_healthy=self.is_healthy,
            max_upload_bytes=MAX_UPLOAD_BYTES,
            upload_slots=asyncio.Semaphore(2),
            result_slots=asyncio.Semaphore(2),
            spool=Spool(2, 1),
            session_cookie=SessionCookie(secure=True),
        )
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    def assert_problem(
        self, response: Response, status: int, code: str
    ) -> dict[str, object]:
        """Check the status and the code of an error, and return its body."""
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(
            response.headers["content-type"], "application/problem+json"
        )
        body: dict[str, object] = response.json()
        self.assertEqual(sorted(body), ["code", "errors", "status", "title"])
        self.assertEqual((body["status"], body["code"]), (status, code))
        return body
