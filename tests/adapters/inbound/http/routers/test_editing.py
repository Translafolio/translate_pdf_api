"""Routes for text blocks, their edits and rendering again."""

from uuid import uuid7

from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.text_block import BoundingBox, TextBlock

from .....support.api import AUTHORIZATION, ApiTestCase
from .....support.factories import run


class EditingRoutesTest(ApiTestCase):
    """A user with a completed run."""

    def setUp(self) -> None:
        """What the use case returns."""
        super().setUp()
        self.run_id = uuid7()
        self.block = TextBlock(
            uuid7(), 2, 1, "Hello", "Hola", True, BoundingBox(1.0, 2.0, 3.0, 4.0)
        )
        self.blocks = f"/v1/runs/{self.run_id}/pages/2/blocks"
        self.edit = f"{self.blocks}/{self.block.id}/edit"

    def test_list(self) -> None:
        """The blocks of one page."""
        self.editing.page_blocks.return_value = [self.block]

        response = self.client.get(self.blocks, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "id": str(self.block.id),
                    "page": 2,
                    "order": 1,
                    "source_text": "Hello",
                    "translated_text": "Hola",
                    "edited": True,
                    "bbox": {"x": 1.0, "y": 2.0, "width": 3.0, "height": 4.0},
                }
            ],
        )
        self.editing.page_blocks.assert_called_once_with(
            self.session.user_id, self.run_id, 2
        )

    def test_save(self) -> None:
        """The block with its new text."""
        self.editing.save.return_value = self.block

        response = self.client.put(
            self.edit, json={"translated_text": "Hola"}, headers=AUTHORIZATION
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], str(self.block.id))
        self.editing.save.assert_called_once_with(
            self.session.user_id, self.run_id, 2, self.block.id, "Hola"
        )

    def test_revert(self) -> None:
        """The block with its machine translation."""
        self.editing.revert.return_value = self.block

        response = self.client.delete(self.edit, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        self.editing.revert.assert_called_once_with(
            self.session.user_id, self.run_id, 2, self.block.id
        )

    def test_render(self) -> None:
        """202 with the run, queued again; pages in order, or all."""
        queued = run(rendering=True)
        self.editing.render.return_value = queued
        for body, pages in (({"pages": [3, 1]}, (1, 3)), ({}, None)):
            with self.subTest(body=body):
                response = self.client.post(
                    f"/v1/runs/{self.run_id}/render", json=body, headers=AUTHORIZATION
                )

                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.json()["rendering"], True)
                self.editing.render.assert_called_with(
                    self.session.user_id, self.run_id, pages
                )

    def test_refusals(self) -> None:
        """Errors of the use case reach the client."""
        self.editing.page_blocks.side_effect = ApplicationError(
            ProblemCode.RESULT_NOT_READY, "Not yet"
        )

        response = self.client.get(self.blocks, headers=AUTHORIZATION)

        self.assert_problem(response, 409, "result_not_ready")

    def test_impossible_pages(self) -> None:
        """A page that can't exist does not exist."""
        for page in (0, 1501):
            with self.subTest(page=page):
                response = self.client.get(
                    f"/v1/runs/{self.run_id}/pages/{page}/blocks",
                    headers=AUTHORIZATION,
                )
                self.assert_problem(response, 404, "not_found")
        self.editing.page_blocks.assert_not_called()

    def test_limits(self) -> None:
        """Bodies out of range."""
        for method, path, body in (
            ("PUT", self.edit, {"translated_text": " "}),
            ("PUT", self.edit, {}),
            ("POST", f"/v1/runs/{self.run_id}/render", {"pages": []}),
        ):
            with self.subTest(method=method, path=path, body=body):
                response = self.client.request(
                    method, path, json=body, headers=AUTHORIZATION
                )
                self.assert_problem(response, 422, "invalid_request")

    def test_secured(self) -> None:
        """Every route needs a token."""
        for method, path in (
            ("GET", self.blocks),
            ("PUT", self.edit),
            ("DELETE", self.edit),
            ("POST", f"/v1/runs/{self.run_id}/render"),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path)
                self.assert_problem(response, 401, "unauthenticated")
