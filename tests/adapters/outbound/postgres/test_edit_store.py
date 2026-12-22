"""Edits of translated text, as the owner of their run sees them."""

from datetime import timedelta
from uuid import uuid7

from translate_pdf_api.adapters.outbound.postgres.edit_store import PostgresEditStore
from translate_pdf_api.application.ports import EditStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode

from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase


class EditStoreTest(DatabaseTestCase):
    """A user with a completed run."""

    def setUp(self) -> None:
        """Create the store and the run."""
        super().setUp()
        self.user_id = self.new_user().id
        self.run_id = self.completed_run(self.user_id)[0].id
        self.store = PostgresEditStore(self.database)
        self.block_id = uuid7()

    def test_save_replace_and_delete(self) -> None:
        """One edit per block, which may go away again."""
        other = uuid7()
        self.store.save_edit(self.user_id, self.run_id, self.block_id, "first")
        self.store.save_edit(self.user_id, self.run_id, self.block_id, "second")
        self.store.save_edit(self.user_id, self.run_id, other, "other")

        self.assertEqual(
            self.store.load_edits(self.user_id, self.run_id),
            {self.block_id: "second", other: "other"},
        )
        self.store.delete_edit(self.user_id, self.run_id, self.block_id)
        self.store.delete_edit(self.user_id, self.run_id, self.block_id)
        self.assertEqual(
            self.store.load_edits(self.user_id, self.run_id), {other: "other"}
        )

    def test_someone_else(self) -> None:
        """Another user's run is not found, and its edits stay hidden and kept."""
        self.store.save_edit(self.user_id, self.run_id, self.block_id, "mine")
        stranger = self.new_user().id

        with self.assertRaises(ApplicationError) as caught:
            self.store.save_edit(stranger, self.run_id, self.block_id, "theirs")
        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)
        with self.assertRaises(ApplicationError):
            self.store.save_edit(self.user_id, uuid7(), self.block_id, "none")
        self.store.delete_edit(stranger, self.run_id, self.block_id)

        self.assertEqual(self.store.load_edits(stranger, self.run_id), {})
        self.assertEqual(
            self.store.load_edits(self.user_id, self.run_id), {self.block_id: "mine"}
        )

    def test_text_extraction(self) -> None:
        """It has no translation to edit."""
        file = self.new_file(self.user_id, b"%PDF-read")
        extraction = self.completed_extraction(self.user_id, file.id)

        with self.assertRaises(ApplicationError) as caught:
            self.store.save_edit(self.user_id, extraction.id, self.block_id, "text")

        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)
        self.assertEqual(self.count("run_edits"), 0)

    def test_delete_unused(self) -> None:
        """Only PDFs unused long enough go, and the edits stay."""
        self.store.save_edit(self.user_id, self.run_id, self.block_id, "mine")
        recent = self.completed_run(self.user_id, b"%PDF-recent")[0].id
        with self.admin() as cursor:
            cursor.execute(
                "INSERT INTO api.edited_results (run_id, content, used_at) VALUES"
                " (%s, %s, CURRENT_TIMESTAMP - interval '3 days'),"
                " (%s, %s, CURRENT_TIMESTAMP)",
                (self.run_id, b"%PDF-old", recent, b"%PDF-new"),
            )

        self.assertEqual(self.store.delete_unused(timedelta(days=2)), 1)
        self.assertEqual(
            self.value("SELECT run_id FROM api.edited_results"), recent
        )
        self.assertEqual(self.count("run_edits"), 1)
        self.assertEqual(self.store.delete_unused(timedelta(days=2)), 0)


class EditStorePortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(PostgresEditStore, EditStore)
