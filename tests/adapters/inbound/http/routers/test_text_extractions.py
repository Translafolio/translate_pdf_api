"""Routes for text extractions, their events and texts."""

from collections.abc import AsyncGenerator
from uuid import uuid7

from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.run import RunEvent, RunEventType
from translate_pdf_api.domain.text_extraction import (
    ExtractedPage,
    TextExtractionOptions,
)

from .....support.api import AUTHORIZATION, ApiTestCase
from .....support.factories import event, text_extraction


class TextExtractionRoutesTest(ApiTestCase):
    """A user with one text extraction."""

    def setUp(self) -> None:
        """What the use case returns."""
        super().setUp()
        self.extraction = text_extraction()
        self.path = f"/v1/text-extractions/{self.extraction.id}"

    def test_create(self) -> None:
        """202 for a new one, and 200 for the unfinished same one."""
        file_id = uuid7()
        for is_new, status in ((True, 202), (False, 200)):
            with self.subTest(is_new=is_new):
                self.text_extractions.start.return_value = (self.extraction, is_new)

                response = self.client.post(
                    f"/v1/files/{file_id}/text-extractions",
                    json={"language": "eng", "pages": [2, 1]},
                    headers=AUTHORIZATION,
                )

                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["id"], str(self.extraction.id))
                self.text_extractions.start.assert_called_with(
                    self.session.user_id,
                    file_id,
                    TextExtractionOptions("eng", pages=(1, 2)),
                )

    def test_list(self) -> None:
        """One page, of one file or of all."""
        self.text_extractions.list_extractions.return_value = [self.extraction] * 2
        file_id = uuid7()

        response = self.client.get(
            f"/v1/text-extractions?file_id={file_id}&limit=1", headers=AUTHORIZATION
        )

        self.assertEqual(len(response.json()["items"]), 1)
        self.assertEqual(response.json()["next_cursor"], str(self.extraction.id))
        self.text_extractions.list_extractions.assert_called_once_with(
            self.session.user_id, file_id, 2, None
        )

    def test_get_and_cancel(self) -> None:
        """Both show the extraction."""
        self.text_extractions.get.return_value = self.extraction
        self.text_extractions.cancel.return_value = self.extraction

        shown = self.client.get(self.path, headers=AUTHORIZATION)
        canceled = self.client.post(f"{self.path}/cancel", headers=AUTHORIZATION)

        self.assertEqual((shown.status_code, canceled.status_code), (200, 202))
        self.assertEqual(shown.json(), canceled.json())
        for call in (self.text_extractions.get, self.text_extractions.cancel):
            call.assert_called_once_with(self.session.user_id, self.extraction.id)

    def test_delete(self) -> None:
        """Nothing to show afterwards."""
        response = self.client.delete(self.path, headers=AUTHORIZATION)

        self.assertEqual((response.status_code, response.content), (204, b""))
        self.text_extractions.delete.assert_called_once_with(
            self.session.user_id, self.extraction.id
        )

    def test_delete_refused(self) -> None:
        """One that is not there, or not over."""
        for code, status in (
            (ProblemCode.NOT_FOUND, 404),
            (ProblemCode.RUN_ACTIVE, 409),
        ):
            with self.subTest(code=code):
                self.text_extractions.delete.side_effect = ApplicationError(code, "No")

                response = self.client.delete(self.path, headers=AUTHORIZATION)

                self.assert_problem(response, status, code.value)

    def test_stream(self) -> None:
        """The events of the extraction, after the last one received."""

        async def events() -> AsyncGenerator[RunEvent | None]:
            yield event(4, RunEventType.RUN_COMPLETED)

        self.live.follow_extraction.return_value = events()

        response = self.client.get(
            f"{self.path}/events/stream",
            headers=AUTHORIZATION | {"Last-Event-ID": "3"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["content-type"], "text/event-stream; charset=utf-8"
        )
        self.assertTrue(response.text.startswith("id: 4\nevent: run_completed\n"))
        self.live.follow_extraction.assert_awaited_once_with(
            self.session, self.extraction.id, 3
        )
        self.live.follow.assert_not_called()

    def test_pages(self) -> None:
        """Those after a page number."""
        self.text_extractions.pages.return_value = [ExtractedPage(3, "text\n\n")]

        response = self.client.get(
            f"{self.path}/pages?after=2&limit=9", headers=AUTHORIZATION
        )

        self.assertEqual(response.json(), [{"page": 3, "text": "text\n\n"}])
        self.text_extractions.pages.assert_called_once_with(
            self.session.user_id, self.extraction.id, 2, 9
        )

    def test_refusals(self) -> None:
        """What the use cases refuse."""
        self.text_extractions.pages.side_effect = ApplicationError(
            ProblemCode.RESULT_NOT_READY, "Wait"
        )
        self.live.follow_extraction.side_effect = ApplicationError(
            ProblemCode.TOO_MANY_STREAMS, "Later"
        )

        for path, status, code in (
            ("pages", 409, "result_not_ready"),
            ("events/stream", 429, "too_many_streams"),
        ):
            with self.subTest(path=path):
                response = self.client.get(f"{self.path}/{path}", headers=AUTHORIZATION)
                self.assert_problem(response, status, code)

    def test_limits(self) -> None:
        """Numbers out of range."""
        for path in (
            f"{self.path}/pages?after=-1",
            f"{self.path}/pages?after=1501",
            f"{self.path}/pages?limit=201",
            "/v1/text-extractions?limit=0",
        ):
            with self.subTest(path=path):
                response = self.client.get(path, headers=AUTHORIZATION)
                self.assert_problem(response, 422, "invalid_request")

    def test_secured(self) -> None:
        """Every route needs a token."""
        for method, path in (
            ("POST", f"/v1/files/{uuid7()}/text-extractions"),
            ("GET", "/v1/text-extractions"),
            ("GET", self.path),
            ("DELETE", self.path),
            ("POST", f"{self.path}/cancel"),
            ("GET", f"{self.path}/events/stream"),
            ("GET", f"{self.path}/pages"),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path)
                self.assert_problem(response, 401, "unauthenticated")
