"""Uploads, downloads and deletion of files."""

import unittest
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.application.files import Files
from translate_pdf_api.application.ports import FileStore, PdfInspector
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import StorageQuota


class FilesTest(unittest.IsolatedAsyncioTestCase):
    """Every call is for one user."""

    def setUp(self) -> None:
        """Replace the store and the inspector."""
        self.store = Mock(spec=FileStore)
        self.inspector = Mock(spec=PdfInspector)
        self.quota = StorageQuota(100)
        self.files = Files(self.store, self.inspector, self.quota)
        self.user_id = uuid7()

    async def test_upload_checks_the_pdf_first(self) -> None:
        """The page count of the check is stored, within the quota."""
        self.inspector.count_pages.return_value = 7
        path = Path("a.pdf")

        result = await self.files.upload(self.user_id, "name", path)

        self.assertIs(result, self.store.add_file.return_value)
        self.inspector.count_pages.assert_awaited_once_with(path)
        self.store.add_file.assert_called_once_with(
            self.user_id, "name", path, 7, self.quota
        )

    async def test_refused_pdf_is_not_stored(self) -> None:
        """The inspector's answer is passed on."""
        self.inspector.count_pages.side_effect = ApplicationError(
            ProblemCode.INVALID_PDF, "Bad"
        )

        with self.assertRaises(ApplicationError):
            await self.files.upload(self.user_id, "name", Path("a.pdf"))

        self.store.add_file.assert_not_called()

    async def test_reads_and_deletes(self) -> None:
        """All pass the user on to the store."""
        file_id, cursor = uuid7(), uuid7()

        self.assertIs(
            self.files.list_files(self.user_id, 3, cursor),
            self.store.list_files.return_value,
        )
        self.assertIs(
            self.files.get(self.user_id, file_id), self.store.get_file.return_value
        )
        self.assertIs(
            self.files.download(self.user_id, file_id),
            self.store.stream_content.return_value,
        )
        self.files.delete(self.user_id, file_id)

        self.store.list_files.assert_called_once_with(self.user_id, 3, cursor)
        self.store.get_file.assert_called_once_with(self.user_id, file_id)
        self.store.stream_content.assert_called_once_with(self.user_id, file_id)
        self.store.delete_file.assert_called_once_with(self.user_id, file_id)
