"""Routes for text blocks, their edits and rendering again."""

from dataclasses import replace
from uuid import uuid7

from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.text_block import (
    BlockEdit,
    BoundingBox,
    EditHistoryEntry,
    TextBlock,
)

from .....support.api import AUTHORIZATION, ApiTestCase
from .....support.factories import NOW, run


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
        self.history = f"{self.blocks}/{self.block.id}/history"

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
            self.session.user_id, self.run_id, 2, self.block.id, "Hola", {}
        )

    def test_create(self) -> None:
        """Adding text requires a box and returns the created block."""
        self.editing.create.return_value = self.block
        response = self.client.post(
            self.blocks,
            headers=AUTHORIZATION,
            json={
                "translated_text": "Hola",
                "bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
                "background_enabled": False,
                "background_color": "#eE66FF",
                "background_opacity": 0.3,
                "text_opacity": 0.2,
                "font_size": 9.5,
                "show_original": False,
            },
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["id"], str(self.block.id))
        self.editing.create.assert_called_once_with(
            self.session.user_id,
            self.run_id,
            2,
            "Hola",
            {
                "bbox": BoundingBox(1, 2, 3, 4),
                "background_enabled": False,
                "background_color": "#eE66FF",
                "background_opacity": 0.3,
                "text_opacity": 0.2,
                "font_size": 9.5,
                "show_original": False,
            },
        )

    def test_save_appearance(self) -> None:
        """New appearance overrides are accepted and returned with the edited block."""
        self.editing.save.return_value = replace(
            self.block, edit=BlockEdit("Hola", font_size=16.5, show_original=True)
        )
        overrides = {"font_size": 16.5, "show_original": True}

        response = self.client.put(
            self.edit,
            json={"translated_text": "Hola", **overrides},
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["font_size"], 16.5)
        self.assertIs(response.json()["show_original"], True)
        self.editing.save.assert_called_once_with(
            self.session.user_id, self.run_id, 2, self.block.id, "Hola", overrides
        )

    def test_revert(self) -> None:
        """The block with its machine translation."""
        self.editing.revert.return_value = self.block

        response = self.client.delete(self.edit, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        self.editing.revert.assert_called_once_with(
            self.session.user_id, self.run_id, 2, self.block.id
        )

    def test_history(self) -> None:
        """Previous text values and replacement times are returned."""
        self.editing.history.return_value = [EditHistoryEntry("Adiós", NOW)]

        response = self.client.get(self.history, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [{"translated_text": "Adiós", "replaced_at": "2026-01-02T03:04:05Z"}],
        )
        self.editing.history.assert_called_once_with(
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
            ("GET", self.history),
            ("PUT", self.edit),
            ("DELETE", self.edit),
            ("POST", f"/v1/runs/{self.run_id}/render"),
        ):
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path)
                self.assert_problem(response, 401, "unauthenticated")
