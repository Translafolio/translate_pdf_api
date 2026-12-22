"""Folders, and the files in them."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid7

from translate_pdf_api.adapters.outbound.postgres.file_store import PostgresFileStore
from translate_pdf_api.adapters.outbound.postgres.folder_store import (
    PostgresFolderStore,
)
from translate_pdf_api.application.ports import FolderStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.folder import Folder

from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase


class FolderStoreTest(DatabaseTestCase):
    """Two users with folders of their own."""

    def setUp(self) -> None:
        """Create both users."""
        super().setUp()
        self.user_id = self.new_user().id
        self.other_id = self.new_user().id
        self.store = PostgresFolderStore(self.database)

    def _add(self, name: str, user_id: UUID | None = None) -> Folder:
        return self.store.create_folder(user_id or self.user_id, name, 10)

    def _folder_of(self, file_id: UUID) -> object:
        return self.value("SELECT folder_id FROM api.files WHERE id = %s", file_id)

    def _assert_refused(self, code: ProblemCode, call: object, *values: object) -> None:
        if not callable(call):
            self.fail("Not a call")
        with self.assertRaises(ApplicationError) as caught:
            call(*values)
        self.assertEqual(caught.exception.code, code)

    def test_list_by_name(self) -> None:
        """Ignoring case, with the number of files, and only the user's own."""
        zoo, comics = self._add("Zoo"), self._add("comics")
        books = self._add("Books")
        self._add("theirs", self.other_id)
        for content in (b"%PDF-1", b"%PDF-2"):
            file = self.new_file(self.user_id, content)
            self.store.move_file(self.user_id, file.id, comics.id)

        found = self.store.list_folders(self.user_id)

        self.assertEqual(
            found,
            [books, Folder(comics.id, "comics", 2, comics.created_at), zoo],
        )

    def test_name_taken(self) -> None:
        """By another folder of the same user, in any case."""
        self._add("Ñandú")
        other = self._add("other")

        self._assert_refused(ProblemCode.FOLDER_NAME_TAKEN, self._add, "ñANDÚ")
        self._assert_refused(
            ProblemCode.FOLDER_NAME_TAKEN,
            self.store.rename_folder,
            self.user_id,
            other.id,
            "ñandú",
        )
        self.assertEqual(self._add("Ñandú", self.other_id).name, "Ñandú")
        self.assertEqual(self.count("folders"), 3)

    def test_rename(self) -> None:
        """Also to its own name in another case, and its files stay."""
        folder = self._add("comics")
        file = self.new_file(self.user_id)
        self.store.move_file(self.user_id, file.id, folder.id)

        for name in ("COMICS", "books"):
            with self.subTest(name=name):
                renamed = self.store.rename_folder(self.user_id, folder.id, name)
                self.assertEqual(
                    renamed, Folder(folder.id, name, 1, folder.created_at)
                )
                self.assertEqual(self.store.list_folders(self.user_id), [renamed])

    def test_too_many(self) -> None:
        """Those of others don't count, and a deleted one makes room."""
        self._add("theirs", self.other_id)
        first = self.store.create_folder(self.user_id, "a", 1)

        self._assert_refused(
            ProblemCode.TOO_MANY_FOLDERS,
            self.store.create_folder,
            self.user_id,
            "b",
            1,
        )
        self.store.delete_folder(self.user_id, first.id)
        self.store.create_folder(self.user_id, "b", 1)

        self.assertEqual(self.count("folders"), 2)

    def test_limit_at_the_same_time(self) -> None:
        """Requests sent at once can't outrun it."""

        def create(number: int) -> bool:
            try:
                self.store.create_folder(self.user_id, f"folder {number}", 3)
            except ApplicationError as error:
                self.assertEqual(error.code, ProblemCode.TOO_MANY_FOLDERS)
                return False
            return True

        with ThreadPoolExecutor(8) as threads:
            created = list(threads.map(create, range(8)))

        self.assertEqual((sum(created), self.count("folders")), (3, 3))

    def test_deleted_account(self) -> None:
        """A request that outlived its account."""
        self._assert_refused(ProblemCode.UNAUTHENTICATED, self._add, "a", uuid7())

    def test_move(self) -> None:
        """In, over and out again."""
        first, second = self._add("first"), self._add("second")
        file = self.new_file(self.user_id)

        for folder_id in (first.id, second.id, None, None):
            with self.subTest(folder_id=folder_id):
                self.store.move_file(self.user_id, file.id, folder_id)
                self.assertEqual(self._folder_of(file.id), folder_id)

    def test_delete(self) -> None:
        """The files stay, in no folder."""
        folder, kept = self._add("a"), self._add("b")
        inside, elsewhere = (
            self.new_file(self.user_id, b"%PDF-1"),
            self.new_file(self.user_id, b"%PDF-2"),
        )
        self.store.move_file(self.user_id, inside.id, folder.id)
        self.store.move_file(self.user_id, elsewhere.id, kept.id)

        self.store.delete_folder(self.user_id, folder.id)

        self.assertIsNone(self._folder_of(inside.id))
        self.assertEqual(self._folder_of(elsewhere.id), kept.id)
        self.assertEqual(self.count("files"), 2)

    def test_delete_a_file_in_a_folder(self) -> None:
        """The folder stays."""
        folder = self._add("a")
        file = self.new_file(self.user_id)
        self.store.move_file(self.user_id, file.id, folder.id)

        PostgresFileStore(self.database).delete_file(self.user_id, file.id)

        self.assertEqual(self.store.list_folders(self.user_id), [folder])

    def test_of_someone_else(self) -> None:
        """Their folders and files are not found, like ones that don't exist."""
        mine, theirs = self._add("mine"), self._add("theirs", self.other_id)
        my_file = self.new_file(self.user_id)
        their_file = self.new_file(self.other_id)

        for folder_id in (theirs.id, uuid7()):
            for call, values in (
                (self.store.rename_folder, (folder_id, "x")),
                (self.store.delete_folder, (folder_id,)),
                (self.store.move_file, (my_file.id, folder_id)),
            ):
                with self.subTest(call=call.__name__, folder_id=folder_id):
                    self._assert_refused(
                        ProblemCode.NOT_FOUND, call, self.user_id, *values
                    )
        for file_id in (their_file.id, uuid7()):
            for target in (mine.id, None):
                with self.subTest(file_id=file_id, target=target):
                    self._assert_refused(
                        ProblemCode.NOT_FOUND,
                        self.store.move_file,
                        self.user_id,
                        file_id,
                        target,
                    )
        self.assertEqual(self.store.list_folders(self.other_id), [theirs])
        self.assertIsNone(self._folder_of(their_file.id))


class PortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same names and parameters."""
        self.assert_implements(PostgresFolderStore, FolderStore)
