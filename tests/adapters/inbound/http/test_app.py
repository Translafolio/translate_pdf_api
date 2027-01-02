"""The wiring of the FastAPI application."""

import unittest
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.testclient import TestClient

from translate_pdf_api.adapters.inbound.http.app import API_PREFIX, create_app


class AppTest(unittest.TestCase):
    """What the app offers."""

    def test_routes(self) -> None:
        """Every operation of the contract, under the prefix."""
        paths = create_app().openapi()["paths"]

        self.assertEqual(API_PREFIX, "/v1")
        self.assertEqual(
            sorted(f"{method.upper()} {path}" for path in paths for method in paths[path]),
            sorted(
                [
                    "DELETE /v1/files/{file_id}",
                    "DELETE /v1/folders/{folder_id}",
                    "DELETE /v1/llm-credentials/{credential_id}",
                    "DELETE /v1/runs/{run_id}/pages/{page}/blocks/{block_id}/edit",
                    "DELETE /v1/sessions",
                    "DELETE /v1/sessions/current",
                    "DELETE /v1/text-extractions/{extraction_id}",
                    "GET /v1/files",
                    "GET /v1/files/{file_id}",
                    "GET /v1/files/{file_id}/content",
                    "GET /v1/files/{file_id}/thumbnail",
                    "GET /v1/folders",
                    "GET /v1/health",
                    "GET /v1/languages",
                    "GET /v1/llm-credentials",
                    "GET /v1/llm-models",
                    "GET /v1/llm-settings",
                    "GET /v1/runs",
                    "GET /v1/runs/{run_id}",
                    "GET /v1/runs/{run_id}/events",
                    "GET /v1/runs/{run_id}/events/stream",
                    "GET /v1/runs/{run_id}/pages/{page}/blocks",
                    "GET /v1/runs/{run_id}/pages/{page}/blocks/{block_id}/history",
                    "GET /v1/runs/{run_id}/result",
                    "GET /v1/text-extractions",
                    "GET /v1/text-extractions/{extraction_id}",
                    "GET /v1/text-extractions/{extraction_id}/events/stream",
                    "GET /v1/text-extractions/{extraction_id}/pages",
                    "GET /v1/users/me",
                    "GET /v1/users/me/token-usage",
                    "GET /v1/users/me/usage",
                    "POST /v1/files",
                    "POST /v1/files/{file_id}/runs",
                    "POST /v1/files/{file_id}/text-extractions",
                    "POST /v1/folders",
                    "POST /v1/llm-credentials",
                    "POST /v1/llm-credentials/test",
                    "POST /v1/password-resets",
                    "POST /v1/password-resets/confirm",
                    "POST /v1/runs/{run_id}/cancel",
                    "POST /v1/runs/{run_id}/pages/{page}/blocks",
                    "POST /v1/runs/{run_id}/render",
                    "POST /v1/sessions",
                    "POST /v1/text-extractions/{extraction_id}/cancel",
                    "POST /v1/tools/arrange",
                    "POST /v1/tools/compress",
                    "POST /v1/tools/images-to-pdf",
                    "POST /v1/tools/merge",
                    "POST /v1/tools/rotate",
                    "POST /v1/tools/split",
                    "POST /v1/users",
                    "POST /v1/users/me/delete",
                    "PUT /v1/files/{file_id}/folder",
                    "PUT /v1/folders/{folder_id}",
                    "PUT /v1/llm-credentials/{credential_id}",
                    "PUT /v1/llm-settings",
                    "PUT /v1/runs/{run_id}/pages/{page}/blocks/{block_id}/edit",
                    "PUT /v1/users/me/password",
                ]
            ),
        )

    def test_no_documentation_and_no_redirects(self) -> None:
        """The contract file is the documentation."""
        client = TestClient(create_app())

        for path in ("/openapi.json", "/docs", "/redoc", "/v1/files/"):
            with self.subTest(path=path):
                response = client.get(path, follow_redirects=False)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.headers["cache-control"], "no-store")

    def test_lifespan(self) -> None:
        """The given lifespan runs around the app."""
        steps: list[str] = []

        @asynccontextmanager
        async def lifespan(app: FastAPI) -> AsyncIterator[None]:
            steps.append("start")
            yield
            steps.append("stop")

        with TestClient(create_app(lifespan)):
            self.assertEqual(steps, ["start"])

        self.assertEqual(steps, ["start", "stop"])
