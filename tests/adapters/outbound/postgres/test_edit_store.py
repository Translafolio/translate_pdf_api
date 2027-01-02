"""Edits of translated text, as the owner of their run sees them."""

from datetime import timedelta
from uuid import UUID, uuid7

from translate_pdf_api.adapters.outbound.postgres.edit_store import PostgresEditStore
from translate_pdf_api.application.ports import EditStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.text_block import BlockEdit, BoundingBox, MachineBlock

from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase

_BOX = BoundingBox(1, 2, 3, 4)
_MACHINE = MachineBlock(1, 1, "source", "machine", _BOX)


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
        self.store.save_edit(
            self.user_id, self.run_id, self.block_id, "first", {}, machine=_MACHINE
        )
        self.store.save_edit(
            self.user_id, self.run_id, self.block_id, "second", {}, machine=_MACHINE
        )
        self.store.save_edit(
            self.user_id, self.run_id, self.block_id, "second", {}, machine=_MACHINE
        )
        self.store.save_edit(self.user_id, self.run_id, other, "other", {}, machine=_MACHINE)

        self.assertEqual(
            self.store.load_edits(self.user_id, self.run_id),
            {self.block_id: BlockEdit("second"), other: BlockEdit("other")},
        )
        self.assertEqual(
            [entry.translated_text for entry in self.store.history(
                self.user_id, self.run_id, self.block_id
            )],
            ["first", "machine"],
        )
        self.store.delete_edit(self.user_id, self.run_id, self.block_id)
        self.store.delete_edit(self.user_id, self.run_id, self.block_id)
        self.assertEqual(
            self.store.load_edits(self.user_id, self.run_id), {other: BlockEdit("other")}
        )
        self.assertEqual(
            [entry.translated_text for entry in self.store.history(
                self.user_id, self.run_id, self.block_id
            )],
            ["second", "first", "machine"],
        )

    def test_someone_else(self) -> None:
        """Another user's run is not found, and its edits stay hidden and kept."""
        self.store.save_edit(
            self.user_id, self.run_id, self.block_id, "mine", {}, machine=_MACHINE
        )
        stranger = self.new_user().id

        with self.assertRaises(ApplicationError) as caught:
            self.store.save_edit(
                stranger, self.run_id, self.block_id, "theirs", {}, machine=_MACHINE
            )
        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)
        with self.assertRaises(ApplicationError):
            self.store.save_edit(
                self.user_id, uuid7(), self.block_id, "none", {}, machine=_MACHINE
            )
        with self.assertRaises(ApplicationError) as caught:
            self.store.delete_edit(stranger, self.run_id, self.block_id)
        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)

        self.assertEqual(self.store.load_edits(stranger, self.run_id), {})
        self.assertEqual(self.store.history(stranger, self.run_id, self.block_id), [])
        self.assertEqual(
            self.store.load_edits(self.user_id, self.run_id), {self.block_id: BlockEdit("mine")}
        )
        self.assertEqual(
            [
                entry.translated_text
                for entry in self.store.history(self.user_id, self.run_id, self.block_id)
            ],
            ["machine"],
        )

    def test_history_keeps_the_exact_machine_text(self) -> None:
        """The machine text can be empty or longer than an accepted edit."""
        long_text = "m" * 10_001
        for machine_text in ("", long_text):
            with self.subTest(length=len(machine_text)):
                block_id = uuid7()
                self.store.save_edit(
                    self.user_id, self.run_id, block_id, "replacement", {},
                    machine=MachineBlock(1, 1, "source", machine_text, _BOX),
                )
                history = self.store.history(self.user_id, self.run_id, block_id)
                self.assertEqual([entry.translated_text for entry in history], [machine_text])
                self.assertIsNotNone(history[0].replaced_at.tzinfo)

    def test_history_cascades_with_run(self) -> None:
        """Deleting the run deletes its edit history with it."""
        self.store.save_edit(
            self.user_id, self.run_id, self.block_id, "mine", {}, machine=_MACHINE
        )

        with self.admin() as cursor:
            cursor.execute("DELETE FROM api.runs WHERE id = %s", (self.run_id,))

        self.assertEqual(self.count("run_edit_history"), 0)

    def test_text_extraction(self) -> None:
        """It has no translation to edit."""
        file = self.new_file(self.user_id, b"%PDF-read")
        extraction = self.completed_extraction(self.user_id, file.id)

        with self.assertRaises(ApplicationError) as caught:
            self.store.save_edit(
                self.user_id, extraction.id, self.block_id, "text", {}, machine=_MACHINE
            )

        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)
        self.assertEqual(self.count("run_edits"), 0)

    def test_delete_unused(self) -> None:
        """Only PDFs unused long enough go, and the edits stay."""
        self.store.save_edit(
            self.user_id, self.run_id, self.block_id, "mine", {}, machine=_MACHINE
        )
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

    def test_style_only_and_reset(self) -> None:
        """Geometry and style persist with machine text, without adding text history."""
        args = (self.user_id, self.run_id, self.block_id)
        moved = BoundingBox(7, 8, 9, 10)
        saved = self.store.save_edit(
            *args,
            "machine",
            {
                "bbox": moved,
                "background_enabled": False,
                "background_color": "#aA00ff",
                "background_opacity": 0.3,
                "text_opacity": 0,
                "font_size": 16.5,
                "show_original": True,
            },
            machine=_MACHINE,
        )
        self.assertEqual(
            saved,
            BlockEdit(
                "machine",
                moved,
                False,
                "#aA00ff",
                0.3,
                0,
                font_size=16.5,
                show_original=True,
            ),
        )
        self.assertEqual(self.store.load_edits(*args[:2]), {self.block_id: saved})
        self.assertEqual(self.store.history(*args), [])

        updated = self.store.save_edit(
            *args,
            "machine",
            {"background_color": None, "show_original": False},
            machine=_MACHINE,
        )
        self.assertEqual(
            updated,
            BlockEdit(
                "machine", moved, False, None, 0.3, 0, font_size=16.5, show_original=False
            ),
        )
        self.assertEqual(self.store.load_edits(*args[:2]), {self.block_id: updated})
        updated = self.store.save_edit(
            *args,
            "machine",
            {"font_size": None, "show_original": None},
            machine=_MACHINE,
        )
        self.assertEqual(updated, BlockEdit("machine", moved, False, None, 0.3, 0))
        self.assertEqual(self.store.load_edits(*args[:2]), {self.block_id: updated})
        self.store.delete_edit(*args, machine_text=_MACHINE.translated_text)
        self.assertEqual(self.store.load_edits(*args[:2]), {})
        self.assertEqual(self.store.history(*args), [])

    def test_replacing_text_with_machine_translation(self) -> None:
        """Removing the final difference leaves no active edit and records the last text."""
        args = (self.user_id, self.run_id, self.block_id)
        self.store.save_edit(*args, "user", {}, machine=_MACHINE)
        edit = self.store.save_edit(*args, "machine", {}, machine=_MACHINE)
        self.assertEqual(edit, BlockEdit("machine"))
        self.assertEqual(self.store.load_edits(*args[:2]), {})
        self.assertEqual(
            [entry.translated_text for entry in self.store.history(*args)],
            [
                "user",
                "machine",
            ],
        )

    def test_added_box_lifecycle(self) -> None:
        """Added boxes can be updated and removed with their history, but not recreated by a PUT."""
        args: tuple[UUID, UUID, UUID] = (self.user_id, self.run_id, self.block_id)
        edit = self.store.save_edit(*args, "note", {"bbox": _BOX}, added_page=1)
        self.assertEqual(edit, BlockEdit("note", _BOX, added_page=1))
        self.assertEqual(self.store.history(*args), [])
        edit = self.store.save_edit(
            *args, "updated", {"bbox": None, "text_opacity": 0.75}
        )
        self.assertEqual(
            edit, BlockEdit("updated", _BOX, text_opacity=0.75, added_page=1)
        )
        self.assertEqual(
            [entry.translated_text for entry in self.store.history(*args)], ["note"]
        )
        self.assertEqual(self.store.load_edits(*args[:2]), {self.block_id: edit})

        self.store.delete_edit(*args)

        self.assertEqual(self.store.load_edits(*args[:2]), {})
        self.assertEqual(self.store.history(*args), [])
        with self.assertRaises(ApplicationError) as caught:
            self.store.save_edit(*args, "missing", {})
        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)


class EditStorePortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(PostgresEditStore, EditStore)
