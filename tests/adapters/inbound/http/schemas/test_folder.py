"""Bodies about folders."""

from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.schemas.folder import (
    FileMoveBody,
    FolderBody,
    FolderInputBody,
)
from translate_pdf_api.domain.folder import Folder

from .....support.factories import NOW
from .....support.schemas import SchemaTestCase


class FolderBodyTest(SchemaTestCase):
    """A folder, its name and the move of a file."""

    def test_fields(self) -> None:
        """Nothing is optional, not even the null that empties a file's folder."""
        self.assert_fields(FolderInputBody, ["name"], {})
        self.assert_fields(FileMoveBody, ["folder_id"], {})
        self.assert_fields(FolderBody, ["id", "name", "file_count", "created_at"], {})

    def test_name(self) -> None:
        """Trimmed before it is measured."""
        self.assert_accepts(
            FolderInputBody, {}, "name", "a", "a" * 60, " " + "ñ" * 60 + "\n"
        )
        self.assert_refuses(
            FolderInputBody, {}, "name", "", "  ", "a" * 61, "a\nb", "a\x00", "\ud800", 1
        )
        self.assertEqual(FolderInputBody(name=" My  comics ").name, "My  comics")

    def test_move(self) -> None:
        """An ID or null."""
        self.assert_accepts(FileMoveBody, {}, "folder_id", str(uuid7()), None)
        self.assert_refuses(FileMoveBody, {}, "folder_id", "abc", "")

    def test_from_domain(self) -> None:
        """Every field of the folder."""
        folder = Folder(uuid7(), "a", 3, NOW)

        self.assertEqual(
            FolderBody.from_domain(folder).model_dump(),
            {"id": folder.id, "name": "a", "file_count": 3, "created_at": NOW},
        )
