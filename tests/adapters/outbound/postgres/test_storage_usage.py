"""What a user's storage holds."""

from unittest.mock import MagicMock
from uuid import UUID, uuid7

from psycopg2.sql import SQL

from translate_pdf_api.adapters.outbound.postgres.run_store import PostgresRunStore
from translate_pdf_api.adapters.outbound.postgres.storage_usage import (
    check_not_full,
    storage_full,
    storage_totals,
    storage_usage,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import StorageQuota, StorageTotals
from translate_pdf_api.domain.run import Run, RunOptions

from ....support.database import DatabaseTestCase, fake_database
from ....support.factories import llm_settings
from ....support.models import ModelTestCase


class StorageUsageTest(DatabaseTestCase):
    """Files, edited PDFs and extracted text of one user."""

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

    def test_extracted_text(self) -> None:
        """Each extraction counts, in bytes and only for its owner."""
        user_id, stranger = self.new_user().id, self.new_user().id
        file = self.new_file(user_id, b"%PDF-1")
        self.completed_extraction(user_id, file.id)
        self.completed_extraction(user_id, file.id)
        self.new_file(stranger, b"%PDF-1")
        with self.admin() as cursor:
            cursor.execute("UPDATE api.extracted_pages SET text = 'é' WHERE page = 1")

        self.assertEqual(self._usage(user_id), (1, 6 + 2 * (2 + 3)))
        self.assertEqual(self._usage(stranger), (1, 6))

    def test_not_full(self) -> None:
        """Up to the last byte."""
        user_id = self.new_user().id
        self.new_file(user_id, b"%PDF-1")
        with self.database.transaction() as cursor:
            check_not_full(cursor, user_id, StorageQuota(7))
            with self.assertRaises(ApplicationError) as caught:
                check_not_full(cursor, user_id, StorageQuota(6))

        self.assertEqual(caught.exception.code, ProblemCode.STORAGE_FULL)


class StorageTotalsTest(DatabaseTestCase):
    """The same storage, split by what happened to the files."""

    def _totals(self, user_id: UUID) -> StorageTotals:
        with self.database.transaction() as cursor:
            totals = storage_totals(cursor, user_id)
            used = storage_usage(cursor, user_id)
        self.assertEqual((totals.file_count, totals.used_bytes), used)
        return totals

    def _set_status(self, run: Run, assignments: str) -> None:
        with self.admin() as cursor:
            query = SQL("UPDATE api.runs SET {} WHERE id = %s")
            cursor.execute(query.format(SQL(assignments)), (run.id,))

    def test_empty(self) -> None:
        """Zeros, not nulls."""
        self.assertEqual(
            self._totals(self.new_user().id), StorageTotals(0, 0, 0, 0, 0, 0, 0)
        )

    def test_by_status(self) -> None:
        """Files of two pages, each of another size, and the PDF edited in one run."""
        user_id = self.new_user().id
        completed, _ = self.completed_run(user_id, b"%PDF-1")
        self.new_run(user_id, b"%PDF-22")
        running = self.new_run(user_id, b"%PDF-333")
        self._set_status(running, "status = 'running', heartbeat_at = now()")
        failed = self.new_run(user_id, b"%PDF-4444")
        self._set_status(
            failed, "status = 'failed', error_code = 'x', finished_at = now()"
        )
        self.new_file(user_id, b"%PDF-55555")
        with self.admin() as cursor:
            cursor.execute(
                "INSERT INTO api.edited_results (run_id, content) VALUES (%s, %s)",
                (completed.id, b"%PDF-edit"),
            )
        self.completed_run(self.new_user().id, b"%PDF-of-someone-else")

        self.assertEqual(
            self._totals(user_id),
            StorageTotals(
                file_count=5,
                page_count=10,
                used_bytes=6 + 7 + 8 + 9 + 10 + 9,
                translated_bytes=6,
                in_progress_bytes=7 + 8,
                edited_bytes=9,
                extracted_bytes=0,
            ),
        )

    def test_only_the_latest_run_counts(self) -> None:
        """A file that is translated again counts once, as in progress."""
        user_id = self.new_user().id
        run, _ = self.completed_run(user_id, b"%PDF-1")
        PostgresRunStore(self.database).create_run(
            user_id, run.file_id, RunOptions("eng", "fra"), llm_settings(), 3
        )

        self.assertEqual(self._totals(user_id), StorageTotals(1, 2, 6, 0, 6, 0, 0))

    def test_text_extractions(self) -> None:
        """Their text counts, but changes nothing in the split by translations."""
        user_id = self.new_user().id
        translated, _ = self.completed_run(user_id, b"%PDF-1")
        self.new_extraction(user_id, translated.file_id)
        self.completed_extraction(user_id, self.new_file(user_id, b"%PDF-22").id)

        self.assertEqual(self._totals(user_id), StorageTotals(2, 4, 13 + 6, 6, 0, 0, 6))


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

    def test_no_totals(self) -> None:
        """Storage that can't be counted is an error."""
        cursor: MagicMock = fake_database(None).transaction.return_value.__enter__()

        with self.assertRaises(RuntimeError):
            storage_totals(cursor, uuid7())
