"""What a user's storage holds."""

from unittest.mock import MagicMock

from translate_pdf_api.adapters.outbound.postgres.storage_usage import (
    storage_full,
    storage_usage,
)
from translate_pdf_api.domain.errors import ProblemCode
from translate_pdf_api.domain.file import StorageQuota

from ....support.database import DatabaseTestCase, fake_database
from ....support.models import ModelTestCase


class StorageUsageTest(DatabaseTestCase):
    """Files and edited PDFs of one user."""

    def _usage(self, user_id: object) -> tuple[int, int]:
        with self.database.transaction() as cursor:
            return storage_usage(cursor, user_id)

    def test_files_and_edited_pdfs(self) -> None:
        """Both count, a content shared with someone else in full, only the user's own."""
        user_id = self.new_user().id
        self.assertEqual(self._usage(user_id), (0, 0))
        run, _ = self.completed_run(user_id, b"%PDF-1")
        self.new_file(user_id, b"%PDF-22", "b.pdf")
        with self.admin() as cursor:
            cursor.execute(
                "INSERT INTO api.edited_results (run_id, content) VALUES (%s, %s)",
                (run.id, b"%PDF-edit"),
            )
        stranger = self.new_user().id
        self.new_file(stranger, b"%PDF-1")

        self.assertEqual(self._usage(user_id), (2, 6 + 7 + len(b"%PDF-edit")))
        self.assertEqual(self._usage(stranger), (1, 6))


class StorageAnswersTest(ModelTestCase):
    """The refusal, and an answer that a working database never gives."""

    def test_full(self) -> None:
        """The limits are named."""
        error = storage_full(StorageQuota(3 * 1024 * 1024, max_files=5))

        self.assertEqual(error.code, ProblemCode.STORAGE_FULL)
        self.assertEqual(
            str(error), "You can store 5 files with 3 MiB in total; delete some first"
        )

    def test_no_count(self) -> None:
        """A quota that can't be checked is an error."""
        cursor: MagicMock = fake_database(None).transaction.return_value.__enter__()

        with self.assertRaises(RuntimeError):
            storage_usage(cursor, None)
