"""Routes for uploaded PDFs."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid7

from httpx2 import Response

from translate_pdf_api.adapters.inbound.http.schemas.run import RunBody
from translate_pdf_api.domain.errors import not_found
from translate_pdf_api.domain.file import (
    ByteRange,
    StorageQuota,
    StorageTotals,
    StorageUsage,
    StoredFile,
    StreamedDownload,
)
from translate_pdf_api.domain.file_filter import FileFilter, FileRunState

from .....support.api import AUTHORIZATION, MAX_UPLOAD_BYTES, ApiTestCase
from .....support.factories import NOW, run

_PDF = b"%PDF-1.7 content"


class FileRoutesTest(ApiTestCase):
    """A user with one file."""

    def setUp(self) -> None:
        """Remember what the use case is given."""
        super().setUp()
        self.file = StoredFile(uuid7(), "a.pdf", 16, 2, NOW)
        self.body: dict[str, object] = {
            "id": str(self.file.id),
            "name": "a.pdf",
            "size_bytes": 16,
            "page_count": 2,
            "translated_pages": 0,
            "folder_id": None,
            "created_at": "2026-01-02T03:04:05Z",
            "latest_run": None,
        }
        self.runs.latest_runs.return_value = {}
        self.runs.translated_pages.return_value = {}
        self.uploaded: list[tuple[UUID, str, bytes]] = []
        self.is_new = True

        async def upload(
            user_id: UUID, name: str, content: Path
        ) -> tuple[StoredFile, bool]:
            self.uploaded.append((user_id, name, content.read_bytes()))
            return self.file, self.is_new

        self.files.upload.side_effect = upload

    def _add_run(self) -> None:
        """Give the file a run with one page, and expect both in the body."""
        latest = run()
        self.runs.latest_runs.return_value = {self.file.id: latest}
        self.runs.translated_pages.return_value = {self.file.id: 1}
        self.body["latest_run"] = RunBody.from_domain(latest).model_dump(mode="json")
        self.body["translated_pages"] = 1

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

    def _download(self, byte_range: str) -> Response:
        return self.client.get(
            f"/v1/files/{self.file.id}/content",
            headers=AUTHORIZATION | {"Range": byte_range},
        )

    def test_list(self) -> None:
        """One page, and a cursor while there is more."""
        self.files.list_files.return_value = [self.file, self.file]

        response = self.client.get("/v1/files?limit=1", headers=AUTHORIZATION)

        self.assertEqual(
            response.json(), {"items": [self.body], "next_cursor": str(self.file.id)}
        )
        self.files.list_files.assert_called_once_with(
            self.session.user_id, 2, None, FileFilter()
        )
        self.runs.latest_runs.assert_called_once_with(
            self.session.user_id, [self.file.id]
        )

    def test_list_with_runs(self) -> None:
        """Each file has its own newest run, or none."""
        self._add_run()
        other = StoredFile(uuid7(), "b.pdf", 16, 2, NOW)
        self.files.list_files.return_value = [other, self.file]

        response = self.client.get("/v1/files", headers=AUTHORIZATION)

        self.assertEqual(
            response.json()["items"],
            [
                self.body
                | {
                    "id": str(other.id),
                    "name": "b.pdf",
                    "translated_pages": 0,
                    "latest_run": None,
                },
                self.body,
            ],
        )
        self.runs.latest_runs.assert_called_once_with(
            self.session.user_id, [other.id, self.file.id]
        )

    def test_list_filtered(self) -> None:
        """By a part of the name, any of several statuses, and the folder."""
        self.files.list_files.return_value = []
        folder_id = uuid7()
        every_status = "&".join(f"status={state}" for state in FileRunState)
        for query, expected in (
            ("q=%C3%B1%25", FileFilter("ñ%")),
            (f"q={'a' * 255}", FileFilter("a" * 255)),
            ("status=none", FileFilter(None, frozenset({FileRunState.NONE}))),
            (
                "q=a&status=queued&status=running",
                FileFilter("a", frozenset({FileRunState.QUEUED, FileRunState.RUNNING})),
            ),
            (every_status, FileFilter(None, frozenset(FileRunState))),
            (f"folder_id={folder_id}", FileFilter(folder_id=folder_id)),
            ("unsorted=true", FileFilter(unsorted=True)),
            ("unsorted=false", FileFilter()),
            (
                f"q=a&status=none&folder_id={folder_id}&unsorted=true",
                FileFilter("a", frozenset({FileRunState.NONE}), folder_id, True),
            ),
        ):
            with self.subTest(query=query):
                response = self.client.get(f"/v1/files?{query}", headers=AUTHORIZATION)
                self.assertEqual(response.status_code, 200)
                self.files.list_files.assert_called_with(
                    self.session.user_id, 51, None, expected
                )

    def test_list_bad_filter(self) -> None:
        """Outside the limits of the contract."""
        for query, field in (
            ("q=", "q"),
            (f"q={'a' * 256}", "q"),
            ("q=%00", "q"),
            ("q=a%0Ab", "q"),
            ("status=", "status.0"),
            ("status=none&status=done", "status.1"),
            ("&".join(["status=none"] * 7), "status"),
            ("folder_id=abc", "folder_id"),
            ("unsorted=maybe", "unsorted"),
        ):
            with self.subTest(query=query):
                body = self.assert_problem(
                    self.client.get(f"/v1/files?{query}", headers=AUTHORIZATION),
                    422,
                    "invalid_request",
                )
                errors = body["errors"]
                if not isinstance(errors, list):
                    self.fail("The errors are not a list")
                self.assertEqual([error["field"] for error in errors], [field])
        self.files.list_files.assert_not_called()

    def test_list_after_a_cursor(self) -> None:
        """The default size, after the given file."""
        self.files.list_files.return_value = []
        cursor = uuid7()

        response = self.client.get(
            f"/v1/files?cursor={cursor}", headers=AUTHORIZATION
        )

        self.assertEqual(response.json(), {"items": [], "next_cursor": None})
        self.files.list_files.assert_called_once_with(
            self.session.user_id, 51, cursor, FileFilter()
        )

    def test_usage(self) -> None:
        """What the user stores, next to the limits."""
        self.files.usage.return_value = StorageUsage(
            StorageTotals(1, 2, 30, 4, 5, 6, 7), StorageQuota(70, 8)
        )

        response = self.client.get("/v1/users/me/usage", headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "file_count": 1,
                "max_files": 8,
                "page_count": 2,
                "used_bytes": 30,
                "max_bytes": 70,
                "translated_bytes": 4,
                "in_progress_bytes": 5,
                "edited_bytes": 6,
                "extracted_bytes": 7,
            },
        )
        self.files.usage.assert_called_once_with(self.session.user_id)

    def test_upload(self) -> None:
        """The use case gets the decoded name and the whole PDF."""
        response = self._upload(name="%C3%B1.pdf", media_type="Application/PDF; x=1")

        self.assertEqual((response.status_code, response.json()), (201, self.body))
        self.assertEqual(self.uploaded, [(self.session.user_id, "ñ.pdf", _PDF)])

    def test_upload_again(self) -> None:
        """An existing file is answered with 200, and with its newest run."""
        self.is_new = False
        self._add_run()

        response = self._upload()

        self.assertEqual((response.status_code, response.json()), (200, self.body))
        self.runs.latest_runs.assert_called_once_with(
            self.session.user_id, [self.file.id]
        )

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
        self._add_run()
        path = f"/v1/files/{self.file.id}"

        response = self.client.get(path, headers=AUTHORIZATION)
        deleted = self.client.delete(path, headers=AUTHORIZATION)

        self.assertEqual((response.json(), deleted.status_code), (self.body, 204))
        self.files.get.assert_called_once_with(self.session.user_id, self.file.id)
        self.files.delete.assert_called_once_with(self.session.user_id, self.file.id)
        self.runs.latest_runs.assert_called_once_with(
            self.session.user_id, [self.file.id]
        )

    def test_move(self) -> None:
        """Into a folder or out of it, answered with the file in its new place."""
        for folder_id in (uuid7(), None):
            with self.subTest(folder_id=folder_id):
                self.files.get.return_value = replace(self.file, folder_id=folder_id)
                value = None if folder_id is None else str(folder_id)

                response = self.client.put(
                    f"/v1/files/{self.file.id}/folder",
                    json={"folder_id": value},
                    headers=AUTHORIZATION,
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), self.body | {"folder_id": value})
                self.folders.move_file.assert_called_with(
                    self.session.user_id, self.file.id, folder_id
                )
                self.files.get.assert_called_with(self.session.user_id, self.file.id)

    def test_move_refused(self) -> None:
        """Without a folder in the body, and when the file or folder is missing."""
        path = f"/v1/files/{self.file.id}/folder"
        for body in ({}, {"folder_id": "abc"}):
            with self.subTest(body=body):
                self.assert_problem(
                    self.client.put(path, json=body, headers=AUTHORIZATION),
                    422,
                    "invalid_request",
                )
        self.folders.move_file.assert_not_called()
        self.folders.move_file.side_effect = not_found()

        response = self.client.put(
            path, json={"folder_id": str(uuid7())}, headers=AUTHORIZATION
        )

        self.assert_problem(response, 404, "not_found")

    def test_download(self) -> None:
        """The PDF, as it was uploaded."""
        self.files.download.return_value = StreamedDownload("a.pdf", 4, iter([b"%PDF"]))

        response = self.client.get(
            f"/v1/files/{self.file.id}/content", headers=AUTHORIZATION
        )

        self.assertEqual((response.status_code, response.content), (200, b"%PDF"))
        self.assertEqual(response.headers["accept-ranges"], "bytes")
        self.files.download.assert_called_once_with(
            self.session.user_id, self.file.id, None
        )

    def test_download_part(self) -> None:
        """206 with the place of the bytes, for each way to ask for one range."""
        for value, requested in (
            ("bytes=1-2", (1, 2)),
            ("bytes=1-", (1, None)),
            ("bytes=-3", (None, 3)),
            (f"bytes={'9' * 18}-{'9' * 18}", (10**18 - 1, 10**18 - 1)),
        ):
            with self.subTest(value=value):
                self.files.download.return_value = StreamedDownload(
                    "a.pdf", 4, iter([b"PD"]), ByteRange(1, 2)
                )
                response = self._download(value)
                self.assertEqual((response.status_code, response.content), (206, b"PD"))
                self.assertEqual(response.headers["content-range"], "bytes 1-2/4")
                self.assertEqual(response.headers["content-length"], "2")
                self.assertEqual(response.headers["accept-ranges"], "bytes")
                self.files.download.assert_called_with(
                    self.session.user_id, self.file.id, requested
                )

    def test_download_unusable_range(self) -> None:
        """Several ranges, and what is not a range, ask for the whole PDF."""
        for value in (
            "bytes=-",
            "bytes=0-1,3-4",
            "bytes=0-1, -1",
            "bytes=a-b",
            "bytes=1",
            "bytes=0-1x",
            "pages=0-1",
            f"bytes=0-{'9' * 19}",
            "a" * 64,
        ):
            with self.subTest(value=value):
                self.files.download.return_value = StreamedDownload(
                    "a.pdf", 4, iter([b"%PDF"])
                )
                response = self._download(value)
                self.assertEqual(
                    (response.status_code, response.content), (200, b"%PDF")
                )
                self.assertNotIn("content-range", response.headers)
                self.files.download.assert_called_with(
                    self.session.user_id, self.file.id, None
                )

    def test_download_outside_the_file(self) -> None:
        """The use case gets the range, and its whole PDF is sent with 200."""
        self.files.download.return_value = StreamedDownload("a.pdf", 4, iter([b"%PDF"]))

        response = self._download("bytes=4-9")

        self.assertEqual((response.status_code, response.content), (200, b"%PDF"))
        self.assertNotIn("content-range", response.headers)
        self.files.download.assert_called_once_with(
            self.session.user_id, self.file.id, (4, 9)
        )

    def test_download_range_limits(self) -> None:
        """A header outside the contract's 1 to 64 characters is refused."""
        for value in ("", "a" * 65):
            with self.subTest(length=len(value)):
                self.assert_problem(self._download(value), 422, "invalid_request")
        self.files.download.assert_not_called()

    def test_thumbnail(self) -> None:
        """A JPEG, which is not a download."""
        self.files.thumbnail.return_value = b"\xff\xd8\xff"

        response = self.client.get(
            f"/v1/files/{self.file.id}/thumbnail", headers=AUTHORIZATION
        )

        self.assertEqual(
            (response.status_code, response.content), (200, b"\xff\xd8\xff")
        )
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.files.thumbnail.assert_awaited_once_with(
            self.session.user_id, self.file.id
        )

    def test_no_thumbnail(self) -> None:
        """404 when the page can't be drawn."""
        self.files.thumbnail.side_effect = not_found()

        response = self.client.get(
            f"/v1/files/{self.file.id}/thumbnail", headers=AUTHORIZATION
        )

        self.assert_problem(response, 404, "not_found")
