"""Private files over shared contents."""

import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid7

from translate_pdf_api.adapters.outbound.postgres import file_store
from translate_pdf_api.adapters.outbound.postgres.file_store import PostgresFileStore
from translate_pdf_api.application.ports import FileStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import StorageQuota, StoredFile

from ....support.database import DatabaseTestCase, fake_database
from ....support.models import ModelTestCase

_PDF = b"%PDF-" + bytes(range(256)) * 4


class FileStoreTestCase(DatabaseTestCase):
    """A user with a store."""

    def setUp(self) -> None:
        """Create both."""
        super().setUp()
        self.user_id = self.new_user().id
        self.store = PostgresFileStore(self.database)

    def add(
        self,
        user_id: UUID,
        content: bytes = _PDF,
        quota: StorageQuota | None = None,
    ) -> tuple[StoredFile, bool]:
        """Store a content under the name a.pdf."""
        with tempfile.NamedTemporaryFile() as source:
            source.write(content)
            source.flush()
            return self.store.add_file(
                user_id,
                "a.pdf",
                Path(source.name),
                3,
                quota or StorageQuota(10_000),
            )

    def assert_refused(self, code: ProblemCode, call: object, *values: object) -> None:
        """Check that a call raises with a code."""
        if not callable(call):
            self.fail("Not a call")
        with self.assertRaises(ApplicationError) as caught:
            call(*values)
        self.assertEqual(caught.exception.code, code)


class AddFileTest(FileStoreTestCase):
    """Deduplication and the quota."""

    def test_stored_and_read(self) -> None:
        """Size and pages of the content."""
        file, is_new = self.add(self.user_id)

        self.assertTrue(is_new)
        self.assertEqual(
            (file.name, file.size_bytes, file.page_count), ("a.pdf", len(_PDF), 3)
        )
        self.assertEqual(self.store.get_file(self.user_id, file.id), file)
        self.assertEqual(self.store.load_content(self.user_id, file.id), _PDF)

    def test_once_per_user(self) -> None:
        """The same upload again returns the file."""
        file, _ = self.add(self.user_id)

        self.assertEqual(self.add(self.user_id), (file, False))

    def test_content_shared_between_users(self) -> None:
        """One content, two files, and neither can tell."""
        mine, _ = self.add(self.user_id)
        theirs, is_new = self.add(self.new_user().id)

        self.assertTrue(is_new)
        self.assertNotEqual(mine.id, theirs.id)
        self.assertEqual(self.value("SELECT count(*) FROM api.file_contents"), 1)

    def test_storage_full(self) -> None:
        """Bytes and files are both limited, shared content included."""
        self.add(self.new_user().id)
        for quota in (StorageQuota(len(_PDF) - 1), StorageQuota(10_000, max_files=0)):
            with self.subTest(quota=quota):
                self.assert_refused(
                    ProblemCode.STORAGE_FULL, self.add, self.user_id, _PDF, quota
                )
        self.assertEqual(self.value("SELECT count(*) FROM api.files"), 1)
        self.add(self.user_id, _PDF, StorageQuota(len(_PDF)))

    def test_deleted_account(self) -> None:
        """An upload that outlived its account."""
        self.assert_refused(ProblemCode.UNAUTHENTICATED, self.add, uuid7())


class ReadTest(FileStoreTestCase):
    """Lists and downloads."""

    def test_list_newest_first_in_pages(self) -> None:
        """Only the user's own."""
        first, _ = self.add(self.user_id, b"%PDF-1")
        second, _ = self.add(self.user_id, b"%PDF-2")
        self.add(self.new_user().id, b"%PDF-3")

        self.assertEqual(
            self.store.list_files(self.user_id, 10, None), [second, first]
        )
        self.assertEqual(self.store.list_files(self.user_id, 1, None), [second])
        self.assertEqual(self.store.list_files(self.user_id, 10, second.id), [first])

    def test_stream_in_pieces(self) -> None:
        """Each piece is read on its own."""
        file, _ = self.add(self.user_id)

        with patch.object(file_store, "_CHUNK_BYTES", 100):
            download = self.store.stream_content(self.user_id, file.id)
            pieces = list(download.chunks)

        self.assertEqual((download.name, download.size_bytes), ("a.pdf", len(_PDF)))
        self.assertEqual(b"".join(pieces), _PDF)
        self.assertEqual(len(pieces), 11)

    def test_deleted_while_streaming(self) -> None:
        """The download ends with an error."""
        file, _ = self.add(self.user_id)
        with patch.object(file_store, "_CHUNK_BYTES", 100):
            chunks = self.store.stream_content(self.user_id, file.id).chunks
            next(chunks)
            self.store.delete_file(self.user_id, file.id)

            self.assert_refused(ProblemCode.NOT_FOUND, next, chunks)

    def test_files_of_others(self) -> None:
        """Not found."""
        theirs, _ = self.add(self.new_user().id)

        for call in (
            self.store.get_file,
            self.store.load_content,
            self.store.stream_content,
            self.store.delete_file,
        ):
            with self.subTest(call=call.__name__):
                self.assert_refused(
                    ProblemCode.NOT_FOUND, call, self.user_id, theirs.id
                )
        self.assertEqual(self.value("SELECT count(*) FROM api.files"), 1)


class PieceOwnershipTest(FileStoreTestCase):
    """The check of a download is not the only one."""

    def test_each_piece_is_read_for_the_owner(self) -> None:
        """Also the query that reads a piece filters by user."""
        theirs, _ = self.add(self.new_user().id)

        with self.assertRaises(ApplicationError) as caught:
            next(self.store._read_chunks(self.user_id, theirs.id, theirs.size_bytes))

        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)


class DeleteFileTest(FileStoreTestCase):
    """A file takes its runs, and maybe its content."""

    def test_content_stays_while_used(self) -> None:
        """Deleted with the last file."""
        other = self.new_user().id
        mine, _ = self.add(self.user_id)
        theirs, _ = self.add(other)

        self.store.delete_file(self.user_id, mine.id)
        self.assertEqual(self.value("SELECT count(*) FROM api.file_contents"), 1)
        self.store.delete_file(other, theirs.id)

        self.assertEqual(self.value("SELECT count(*) FROM api.file_contents"), 0)

    def test_active_run(self) -> None:
        """The file stays."""
        run = self.new_run(self.user_id)

        self.assert_refused(
            ProblemCode.RUN_ACTIVE, self.store.delete_file, self.user_id, run.file_id
        )


class ImpossibleAnswerTest(ModelTestCase):
    """Answers that a working database never gives."""

    def _add(self, *rows: object) -> None:
        store = PostgresFileStore(fake_database(*rows))
        with tempfile.NamedTemporaryFile() as source:
            store.add_file(
                uuid7(), "a.pdf", Path(source.name), 1, StorageQuota(10)
            )

    def test_no_count(self) -> None:
        """A quota that can't be checked is an error."""
        with self.assertRaises(RuntimeError):
            self._add((1,), None, None)

    def test_no_new_file(self) -> None:
        """A file that can't be returned is an error."""
        with self.assertRaises(RuntimeError):
            self._add((1,), None, (0, 0), (1,), None)

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(PostgresFileStore, FileStore)
