"""Folders of a user."""

from datetime import datetime
from uuid import UUID

from translate_pdf_api.domain.folder import MAX_FOLDERS, Folder

from ..support.models import ModelTestCase


class FolderTest(ModelTestCase):
    """The shape of the model."""

    def test_model(self) -> None:
        """A name, and how many files are in it."""
        self.assert_dataclass(
            Folder,
            {"id": UUID, "name": str, "file_count": int, "created_at": datetime},
        )
        self.assertEqual(MAX_FOLDERS, 500)
