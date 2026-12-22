"""Folders for the files of a user."""

import unittest
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.application.folders import Folders
from translate_pdf_api.application.ports import FolderStore


class FoldersTest(unittest.TestCase):
    """Every call is for one user."""

    def setUp(self) -> None:
        """Replace the store."""
        self.store = Mock(spec=FolderStore)
        self.folders = Folders(self.store)
        self.user_id = uuid7()
        self.folder_id = uuid7()

    def test_read_and_write(self) -> None:
        """The answers of the store, with the limit for a new folder."""
        self.assertIs(
            self.folders.list_folders(self.user_id),
            self.store.list_folders.return_value,
        )
        self.assertIs(
            self.folders.create(self.user_id, "a"),
            self.store.create_folder.return_value,
        )
        self.assertIs(
            self.folders.rename(self.user_id, self.folder_id, "b"),
            self.store.rename_folder.return_value,
        )
        self.store.list_folders.assert_called_once_with(self.user_id)
        self.store.create_folder.assert_called_once_with(self.user_id, "a", 500)
        self.store.rename_folder.assert_called_once_with(
            self.user_id, self.folder_id, "b"
        )

    def test_delete_and_move(self) -> None:
        """Passed on."""
        file_id = uuid7()

        self.folders.delete(self.user_id, self.folder_id)
        self.folders.move_file(self.user_id, file_id, self.folder_id)

        self.store.delete_folder.assert_called_once_with(self.user_id, self.folder_id)
        self.store.move_file.assert_called_once_with(
            self.user_id, file_id, self.folder_id
        )
