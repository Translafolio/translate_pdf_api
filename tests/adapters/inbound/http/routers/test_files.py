"""Routes for uploaded PDFs."""

from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid7

from httpx2 import Response

from translate_pdf_api.domain.file import StoredFile, StreamedDownload

from .....support.api import AUTHORIZATION, MAX_UPLOAD_BYTES, ApiTestCase
from .....support.factories import NOW

_PDF = b"%PDF-1.7 content"


class FileRoutesTest(ApiTestCase):
    """A user with one file."""

    def setUp(self) -> None:
        """Remember what the use case is given."""
        super().setUp()
        self.file = StoredFile(uuid7(), "a.pdf", 16, 2, NOW)
        self.body = {
            "id": str(self.file.id),
            "name": "a.pdf",
            "size_bytes": 16,
            "page_count": 2,
            "created_at": "2026-01-02T03:04:05Z",
        }
        self.uploaded: list[tuple[UUID, str, bytes]] = []
        self.is_new = True

        async def upload(
            user_id: UUID, name: str, content: Path
        ) -> tuple[StoredFile, bool]:
            self.uploaded.append((user_id, name, content.read_bytes()))
            return self.file, self.is_new

        self.files.upload.side_effect = upload

    def _upload(
        self,
        content: bytes | Iterator[bytes] = _PDF,
        name: str | None = "a.pdf",
        media_type: str = "application/pdf",
    ) -> Response:
        headers = AUTHORIZATION | {"Content-Type": media_type}
        if name is not None:
            headers["X-File-Name"] = name
        return self.client.post("/v1/files", content=content, headers=headers)

    def test_list(self) -> None:
        """One page, and a cursor while there is more."""
        self.files.list_files.return_value = [self.file, self.file]

        response = self.client.get("/v1/files?limit=1", headers=AUTHORIZATION)

        self.assertEqual(
            response.json(), {"items": [self.body], "next_cursor": str(self.file.id)}
        )
        self.files.list_files.assert_called_once_with(self.session.user_id, 2, None)

    def test_list_after_a_cursor(self) -> None:
        """The default size, after the given file."""
        self.files.list_files.return_value = []
        cursor = uuid7()

        response = self.client.get(
            f"/v1/files?cursor={cursor}", headers=AUTHORIZATION
        )

        self.assertEqual(response.json(), {"items": [], "next_cursor": None})
        self.files.list_files.assert_called_once_with(self.session.user_id, 51, cursor)

    def test_upload(self) -> None:
        """The use case gets the decoded name and the whole PDF."""
        response = self._upload(name="%C3%B1.pdf", media_type="Application/PDF; x=1")

        self.assertEqual((response.status_code, response.json()), (201, self.body))
        self.assertEqual(self.uploaded, [(self.session.user_id, "ñ.pdf", _PDF)])

    def test_upload_again(self) -> None:
        """An existing file is answered with 200."""
        self.is_new = False

        self.assertEqual(self._upload().status_code, 200)

    def test_upload_wrong_type(self) -> None:
        """Only PDFs."""
        response = self._upload(media_type="text/plain")

        self.assert_problem(response, 415, "unsupported_media_type")
        self.files.upload.assert_not_called()

    def test_upload_bad_name(self) -> None:
        """Names that can't be used, and ones that are not UTF-8."""
        for name, message in (
            ("%FF", "Percent-encode the name as UTF-8"),
            ("a%2Fb", "Slashes and control characters are not allowed"),
            ("%20", "Use 1 to 255 characters"),
        ):
            with self.subTest(name=name):
                body = self.assert_problem(
                    self._upload(name=name), 422, "invalid_request"
                )
                self.assertEqual(
                    body["errors"], [{"field": "X-File-Name", "message": message}]
                )
        for missing in (None, "", "a" * 1025):
            with self.subTest(name=missing):
                self.assert_problem(
                    self._upload(name=missing), 422, "invalid_request"
                )
        self.files.upload.assert_not_called()

    def test_upload_too_large(self) -> None:
        """Refused by the announced length, or while it is read."""
        large = b"a" * (MAX_UPLOAD_BYTES + 1)
        for content in (large, iter([large[:-1], b"a"])):
            with self.subTest(content=type(content).__name__):
                body = self.assert_problem(
                    self._upload(content), 413, "file_too_large"
                )
                self.assertEqual(body["title"], "The PDF must be at most 1 MiB")
        self.files.upload.assert_not_called()

    def test_upload_at_the_limit(self) -> None:
        """The last allowed byte still counts."""
        response = self._upload(iter([b"a" * MAX_UPLOAD_BYTES]))

        self.assertEqual(response.status_code, 201)

    def test_get_and_delete(self) -> None:
        """Both for the user only."""
        self.files.get.return_value = self.file
        path = f"/v1/files/{self.file.id}"

        response = self.client.get(path, headers=AUTHORIZATION)
        deleted = self.client.delete(path, headers=AUTHORIZATION)

        self.assertEqual((response.json(), deleted.status_code), (self.body, 204))
        self.files.get.assert_called_once_with(self.session.user_id, self.file.id)
        self.files.delete.assert_called_once_with(self.session.user_id, self.file.id)

    def test_download(self) -> None:
        """The PDF, as it was uploaded."""
        self.files.download.return_value = StreamedDownload("a.pdf", 4, iter([b"%PDF"]))

        response = self.client.get(
            f"/v1/files/{self.file.id}/content", headers=AUTHORIZATION
        )

        self.assertEqual((response.status_code, response.content), (200, b"%PDF"))
        self.files.download.assert_called_once_with(self.session.user_id, self.file.id)
