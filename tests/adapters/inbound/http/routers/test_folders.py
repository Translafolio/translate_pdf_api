"""Routes for folders."""

from uuid import uuid7

from translate_pdf_api.domain.errors import ApplicationError, ProblemCode, not_found
from translate_pdf_api.domain.folder import Folder

from .....support.api import AUTHORIZATION, ApiTestCase
from .....support.factories import NOW


class FolderRoutesTest(ApiTestCase):
    """A user with one folder."""

    def setUp(self) -> None:
        """Expect it in the answers."""
        super().setUp()
        self.folder = Folder(uuid7(), "Comics", 2, NOW)
        self.path = f"/v1/folders/{self.folder.id}"
        self.body = {
            "id": str(self.folder.id),
            "name": "Comics",
            "file_count": 2,
            "created_at": "2026-01-02T03:04:05Z",
        }

    def test_list(self) -> None:
        """All of them at once."""
        self.folders.list_folders.return_value = [self.folder]

        response = self.client.get("/v1/folders", headers=AUTHORIZATION)

        self.assertEqual((response.status_code, response.json()), (200, [self.body]))
        self.folders.list_folders.assert_called_once_with(self.session.user_id)

    def test_create_and_rename(self) -> None:
        """Both take the trimmed name."""
        self.folders.create.return_value = self.folder
        self.folders.rename.return_value = self.folder
        name = {"name": " Comics "}

        created = self.client.post("/v1/folders", json=name, headers=AUTHORIZATION)
        renamed = self.client.put(self.path, json=name, headers=AUTHORIZATION)

        self.assertEqual((created.status_code, created.json()), (201, self.body))
        self.assertEqual((renamed.status_code, renamed.json()), (200, self.body))
        self.folders.create.assert_called_once_with(self.session.user_id, "Comics")
        self.folders.rename.assert_called_once_with(
            self.session.user_id, self.folder.id, "Comics"
        )

    def test_refused(self) -> None:
        """Bad names, and the errors of the use case."""
        self.assert_problem(
            self.client.post("/v1/folders", json={"name": " "}, headers=AUTHORIZATION),
            422,
            "invalid_request",
        )
        self.folders.create.assert_not_called()
        for code in (ProblemCode.FOLDER_NAME_TAKEN, ProblemCode.TOO_MANY_FOLDERS):
            with self.subTest(code=code):
                self.folders.create.side_effect = ApplicationError(code, "Title")
                response = self.client.post(
                    "/v1/folders", json={"name": "a"}, headers=AUTHORIZATION
                )
                self.assert_problem(response, 409, code.value)

    def test_delete(self) -> None:
        """No content, or not found."""
        response = self.client.delete(self.path, headers=AUTHORIZATION)

        self.assertEqual((response.status_code, response.content), (204, b""))
        self.folders.delete.assert_called_once_with(
            self.session.user_id, self.folder.id
        )
        self.folders.delete.side_effect = not_found()
        self.assert_problem(
            self.client.delete(self.path, headers=AUTHORIZATION), 404, "not_found"
        )

    def test_secured(self) -> None:
        """Without a token, nothing happens."""
        for method, path in (
            ("GET", "/v1/folders"),
            ("POST", "/v1/folders"),
            ("PUT", self.path),
            ("DELETE", self.path),
            ("PUT", f"/v1/files/{uuid7()}/folder"),
        ):
            with self.subTest(method=method, path=path):
                self.assert_problem(
                    self.client.request(method, path), 401, "unauthenticated"
                )
        self.folders.delete.assert_not_called()
