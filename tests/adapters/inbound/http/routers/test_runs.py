"""Routes for runs, events and results."""

from collections.abc import AsyncGenerator
from dataclasses import replace
from uuid import uuid7

from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import Download
from translate_pdf_api.domain.run import RunEvent, RunEventType, RunOptions

from .....support.api import AUTHORIZATION, ApiTestCase
from .....support.factories import event, llm_settings, run

_OPTIONS = {"source_language": "eng", "target_language": "es-MX"}


class RunRoutesTest(ApiTestCase):
    """A user with one run."""

    def setUp(self) -> None:
        """What the use case returns."""
        super().setUp()
        self.run_ = run()

    def test_create(self) -> None:
        """202 for a new run, with the models of the request."""
        self.runs.start.return_value = (self.run_, True)
        settings = llm_settings()
        step = {
            "credential_id": str(settings.default.credential_id),
            "model": "model",
        }
        file_id = uuid7()

        response = self.client.post(
            f"/v1/files/{file_id}/runs",
            json=_OPTIONS | {"pages": [2, 1], "llm": {"default": step}},
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["id"], str(self.run_.id))
        self.runs.start.assert_called_once_with(
            self.session.user_id,
            file_id,
            RunOptions("eng", "es-MX", pages=(1, 2)),
            settings,
        )

    def test_create_again(self) -> None:
        """200 for the unfinished one."""
        self.runs.start.return_value = (self.run_, False)

        response = self.client.post(
            f"/v1/files/{self.run_.file_id}/runs",
            json=_OPTIONS,
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.runs.start.call_args.args[3])

    def test_list(self) -> None:
        """One page, of one file or of all."""
        self.runs.list_runs.return_value = [self.run_, self.run_]
        file_id = uuid7()

        response = self.client.get(
            f"/v1/runs?file_id={file_id}&limit=1", headers=AUTHORIZATION
        )

        self.assertEqual(len(response.json()["items"]), 1)
        self.assertEqual(response.json()["next_cursor"], str(self.run_.id))
        self.runs.list_runs.assert_called_once_with(
            self.session.user_id, file_id, 2, None
        )

    def test_get_and_cancel(self) -> None:
        """Both show the run."""
        self.runs.get.return_value = self.run_
        self.runs.cancel.return_value = self.run_
        path = f"/v1/runs/{self.run_.id}"

        shown = self.client.get(path, headers=AUTHORIZATION)
        canceled = self.client.post(f"{path}/cancel", headers=AUTHORIZATION)

        self.assertEqual((shown.status_code, canceled.status_code), (200, 202))
        self.assertEqual(shown.json(), canceled.json())
        self.runs.get.assert_called_once_with(self.session.user_id, self.run_.id)
        self.runs.cancel.assert_called_once_with(self.session.user_id, self.run_.id)

    def test_events(self) -> None:
        """Those after a sequence number."""
        self.runs.events.return_value = [event(3, RunEventType.RUN_STARTED)]

        response = self.client.get(
            f"/v1/runs/{self.run_.id}/events?after=2&limit=9", headers=AUTHORIZATION
        )

        self.assertEqual(response.json()[0]["sequence"], 3)
        self.runs.events.assert_called_once_with(
            self.session.user_id, self.run_.id, 2, 9
        )

    def test_stream(self) -> None:
        """Server-sent events, with comments while nothing happens."""
        saved = replace(event(4, RunEventType.RUN_COMPLETED), sequence=4)

        async def events() -> AsyncGenerator[RunEvent | None]:
            yield None
            yield saved

        self.live.follow.return_value = events()

        response = self.client.get(
            f"/v1/runs/{self.run_.id}/events/stream",
            headers=AUTHORIZATION | {"Last-Event-ID": "3"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["content-type"], "text/event-stream; charset=utf-8"
        )
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        keep_alive, message, end = response.text.split("\n\n")
        self.assertEqual((keep_alive, end), (": keep-alive", ""))
        lines = message.split("\n")
        self.assertEqual(lines[:2], ["id: 4", "event: run_completed"])
        self.assertTrue(lines[2].startswith('data: {"sequence":4,'))
        self.live.follow.assert_awaited_once_with(self.session, self.run_.id, 3)

    def test_result(self) -> None:
        """The translated PDF."""
        self.runs.result.return_value = Download("a.es-MX.pdf", b"%PDF result")

        response = self.client.get(
            f"/v1/runs/{self.run_.id}/result", headers=AUTHORIZATION
        )

        self.assertEqual(response.content, b"%PDF result")
        self.assertEqual(response.headers["content-length"], "11")
        self.assertIn("a.es-MX.pdf", response.headers["content-disposition"])
        self.runs.result.assert_called_once_with(self.session.user_id, self.run_.id)

    def test_result_not_ready(self) -> None:
        """The space that was reserved is freed again."""
        self.runs.result.side_effect = ApplicationError(
            ProblemCode.RESULT_NOT_READY, "Wait"
        )
        path = f"/v1/runs/{self.run_.id}/result"

        for _ in range(3):
            response = self.client.get(path, headers=AUTHORIZATION)
            self.assert_problem(response, 409, "result_not_ready")

    def test_limits(self) -> None:
        """Numbers out of range."""
        run_id = self.run_.id
        for path in (
            f"/v1/runs/{run_id}/events?after=-1",
            f"/v1/runs/{run_id}/events?after={2**31}",
            f"/v1/runs/{run_id}/events?limit=201",
            "/v1/runs?limit=0",
        ):
            with self.subTest(path=path):
                response = self.client.get(path, headers=AUTHORIZATION)
                self.assert_problem(response, 422, "invalid_request")
