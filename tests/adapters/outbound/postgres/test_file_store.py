"""Private files over shared contents."""

import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid7

from translate_pdf_api.adapters.outbound.postgres import file_store
from translate_pdf_api.adapters.outbound.postgres.extraction_store import (
    PostgresTextExtractionStore,
)
from translate_pdf_api.adapters.outbound.postgres.file_store import PostgresFileStore
from translate_pdf_api.adapters.outbound.postgres.folder_store import (
    PostgresFolderStore,
)
from translate_pdf_api.adapters.outbound.postgres.run_store import PostgresRunStore
from translate_pdf_api.application.ports import FileStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import (
    ByteRange,
    StorageQuota,
    StorageTotals,
    StoredFile,
)
from translate_pdf_api.domain.file_filter import FileFilter, FileRunState
from translate_pdf_api.domain.run import RunOptions

from ....support.database import DatabaseTestCase, fake_database
from ....support.factories import llm_settings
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

        every = FileFilter()
        self.assertEqual(
            self.store.list_files(self.user_id, 10, None, every), [second, first]
        )
        self.assertEqual(self.store.list_files(self.user_id, 1, None, every), [second])
        self.assertEqual(
            self.store.list_files(self.user_id, 10, second.id, every), [first]
        )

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
            self.store.get_thumbnail,
            self.store.delete_file,
        ):
            with self.subTest(call=call.__name__):
                self.assert_refused(
                    ProblemCode.NOT_FOUND, call, self.user_id, theirs.id
                )
        self.assertEqual(self.value("SELECT count(*) FROM api.files"), 1)


class FilterTest(FileStoreTestCase):
    """Lists of some of the user's files."""

    def _names(self, file_filter: FileFilter, before: UUID | None = None) -> list[str]:
        files = self.store.list_files(self.user_id, 10, before, file_filter)
        return [file.name for file in files]

    def _add_named(self, *names: str) -> None:
        for name in names:
            self.new_file(self.user_id, f"%PDF-{name}".encode(), name)

    def test_name(self) -> None:
        """Anywhere in it, in any case, and only the user's own."""
        self._add_named("One Piece.pdf", "Ñandú.pdf", "piece.pdf")
        self.new_file(self.new_user().id, b"%PDF-theirs", "piece of theirs.pdf")

        for text, names in (
            ("PIECE", ["piece.pdf", "One Piece.pdf"]),
            ("e p", ["One Piece.pdf"]),
            ("ñANDÚ", ["Ñandú.pdf"]),
            ("missing", []),
            ("", ["piece.pdf", "Ñandú.pdf", "One Piece.pdf"]),
        ):
            with self.subTest(text=text):
                self.assertEqual(self._names(FileFilter(text)), names)

    def test_wildcards_are_literal(self) -> None:
        """The special characters of LIKE only match themselves."""
        self._add_named("100% a.pdf", "100 a.pdf", "a_b.pdf", "a-b.pdf", "a\\b.pdf")

        for text, names in (
            ("%", ["100% a.pdf"]),
            ("0% a", ["100% a.pdf"]),
            ("1%a", []),
            ("_", ["a_b.pdf"]),
            ("a_b", ["a_b.pdf"]),
            ("\\", ["a\\b.pdf"]),
            ("a\\b", ["a\\b.pdf"]),
            ("\\%", []),
            ("\\_", []),
        ):
            with self.subTest(text=text):
                self.assertEqual(self._names(FileFilter(text)), names)

    def _add_every_state(self) -> dict[FileRunState, str]:
        """Store a file in each state, oldest first, and return their names."""
        names: dict[FileRunState, str] = {}
        for state in FileRunState:
            name = names[state] = f"{state.value}.pdf"
            file = self.new_file(self.user_id, f"%PDF-{name}".encode(), name)
            if state is FileRunState.NONE:
                continue
            PostgresRunStore(self.database).create_run(
                self.user_id, file.id, RunOptions("eng", "fra"), llm_settings(), 100
            )
            with self.admin() as cursor:
                cursor.execute(
                    """
                    UPDATE api.runs SET
                        status = %(state)s::api.run_status,
                        heartbeat_at = CASE WHEN %(state)s = 'running' THEN now() END,
                        cache_hit = CASE WHEN %(state)s = 'completed' THEN FALSE END,
                        error_code = CASE WHEN %(state)s = 'failed' THEN 'x' END,
                        finished_at = CASE
                            WHEN %(state)s IN ('completed', 'failed', 'canceled')
                            THEN now()
                        END
                    WHERE file_id = %(file)s
                    """,
                    {"state": state.value, "file": file.id},
                )
        return names

    def test_state(self) -> None:
        """One, several, or no run at all."""
        names = self._add_every_state()

        for state, name in names.items():
            with self.subTest(state=state):
                self.assertEqual(
                    self._names(FileFilter(states=frozenset({state}))), [name]
                )
        some = frozenset({FileRunState.NONE, FileRunState.FAILED})
        self.assertEqual(self._names(FileFilter(states=some)), ["failed.pdf", "none.pdf"])
        self.assertEqual(self._names(FileFilter()), list(names.values())[::-1])

    def test_only_the_latest_run_counts(self) -> None:
        """An older one says nothing about the file."""
        run, _ = self.completed_run(self.user_id)
        PostgresRunStore(self.database).create_run(
            self.user_id, run.file_id, RunOptions("eng", "fra"), llm_settings(), 3
        )

        for state, names in (
            (FileRunState.COMPLETED, []),
            (FileRunState.QUEUED, ["a.pdf"]),
        ):
            with self.subTest(state=state):
                self.assertEqual(
                    self._names(FileFilter(states=frozenset({state}))), names
                )

    def test_folder(self) -> None:
        """In one folder, or in none, but never both."""
        folders = PostgresFolderStore(self.database)
        first = folders.create_folder(self.user_id, "first", 10).id
        second = folders.create_folder(self.user_id, "second", 10).id
        self._add_named("a.pdf", "b.pdf", "c.pdf", "loose.pdf")
        ids = {
            file.name: file.id
            for file in self.store.list_files(self.user_id, 10, None, FileFilter())
        }
        for name, folder_id in (("a.pdf", first), ("b.pdf", first), ("c.pdf", second)):
            folders.move_file(self.user_id, ids[name], folder_id)
        unused = frozenset({FileRunState.NONE})

        for file_filter, names in (
            (FileFilter(folder_id=first), ["b.pdf", "a.pdf"]),
            (FileFilter(folder_id=second), ["c.pdf"]),
            (FileFilter(folder_id=uuid7()), []),
            (FileFilter(unsorted=True), ["loose.pdf"]),
            (FileFilter(folder_id=first, unsorted=True), []),
            (FileFilter("a", unused, first), ["a.pdf"]),
            (FileFilter("a", unused, unsorted=True), []),
            (FileFilter(None, frozenset({FileRunState.QUEUED}), first), []),
        ):
            with self.subTest(file_filter=file_filter):
                self.assertEqual(self._names(file_filter), names)
        self.assertEqual(
            self._names(FileFilter(folder_id=first), ids["b.pdf"]), ["a.pdf"]
        )
        self.assertEqual(
            self.store.get_file(self.user_id, ids["c.pdf"]).folder_id, second
        )
        self.assertEqual(
            self.new_file(self.user_id, b"%PDF-c.pdf").folder_id, second
        )

    def test_folder_of_someone_else(self) -> None:
        """Has no files, as if it did not exist."""
        other = self.new_user().id
        folders = PostgresFolderStore(self.database)
        theirs = folders.create_folder(other, "theirs", 10).id
        folders.move_file(other, self.new_file(other).id, theirs)

        self.assertEqual(self._names(FileFilter(folder_id=theirs)), [])

    def test_text_extractions_do_not_count(self) -> None:
        """A file that was only read has no state, and a translation keeps its own."""
        read, _ = self.add(self.user_id, b"%PDF-read")
        self.completed_extraction(self.user_id, read.id)
        translated, _ = self.completed_run(self.user_id, b"%PDF-translated")
        self.new_extraction(self.user_id, translated.file_id)

        for state, expected in (
            (FileRunState.NONE, [read.id]),
            (FileRunState.COMPLETED, [translated.file_id]),
            (FileRunState.QUEUED, []),
        ):
            with self.subTest(state=state):
                found = self.store.list_files(
                    self.user_id, 10, None, FileFilter(states=frozenset({state}))
                )
                self.assertEqual([file.id for file in found], expected)

    def test_together(self) -> None:
        """Name, state and page all have to match."""
        self._add_named("first a.pdf", "b.pdf", "second a.pdf")
        self.new_run(self.user_id, b"%PDF-run")
        unused = FileFilter("a.pdf", frozenset({FileRunState.NONE}))

        newest = self.store.list_files(self.user_id, 1, None, unused)

        self.assertEqual([file.name for file in newest], ["second a.pdf"])
        self.assertEqual(self._names(unused, newest[0].id), ["first a.pdf"])


class ByteRangeTest(FileStoreTestCase):
    """Downloads of a part of a file."""

    def setUp(self) -> None:
        """A file of three pieces, the last of them short."""
        super().setUp()
        numbers = b"".join(number.to_bytes(4) for number in range(600_000))
        self.content = b"%PDF-" + numbers
        self.file, _ = self.add(
            self.user_id, self.content, StorageQuota(len(self.content))
        )

    def test_parts(self) -> None:
        """Exactly the bytes asked for, in pieces of 1 MiB counted from the first."""
        piece = 1024 * 1024
        last = len(self.content) - 1
        for part, sizes in (
            (ByteRange(0, 0), [1]),
            (ByteRange(last, last), [1]),
            (ByteRange(piece - 10, piece + 9), [20]),
            (ByteRange(0, piece - 1), [piece]),
            (ByteRange(0, piece), [piece, 1]),
            (ByteRange(7, 2 * piece + 7), [piece, piece, 1]),
            (ByteRange(piece, last), [piece, last + 1 - 2 * piece]),
        ):
            with self.subTest(part=part):
                download = self.store.stream_content(self.user_id, self.file.id, part)
                pieces = list(download.chunks)

                self.assertEqual([len(chunk) for chunk in pieces], sizes)
                # Not assertEqual, which would describe a difference for minutes.
                self.assertTrue(
                    b"".join(pieces) == self.content[part.start : part.end + 1]
                )
                self.assertEqual(
                    (download.size_bytes, download.part), (len(self.content), part)
                )

    def test_whole_file(self) -> None:
        """Without a part, everything."""
        download = self.store.stream_content(self.user_id, self.file.id)

        self.assertIsNone(download.part)
        self.assertTrue(b"".join(download.chunks) == self.content)


class ThumbnailTest(FileStoreTestCase):
    """The picture of the first page."""

    def test_saved_once(self) -> None:
        """Nothing at first, and the first one stays."""
        file, _ = self.add(self.user_id)
        self.assertIsNone(self.store.get_thumbnail(self.user_id, file.id))

        self.store.save_thumbnail(self.user_id, file.id, b"first")
        self.store.save_thumbnail(self.user_id, file.id, b"second")

        self.assertEqual(self.store.get_thumbnail(self.user_id, file.id), b"first")

    def test_failure(self) -> None:
        """Not found from then on, for every equal PDF and also if drawn later."""
        other = self.new_user().id
        mine, _ = self.add(self.user_id)
        theirs, _ = self.add(other)

        self.store.save_thumbnail(self.user_id, mine.id, None)

        for user_id, file in ((self.user_id, mine), (other, theirs)):
            with self.subTest(mine=file is mine):
                self.assert_refused(
                    ProblemCode.NOT_FOUND, self.store.get_thumbnail, user_id, file.id
                )
        self.assertEqual(self.store.get_file(self.user_id, mine.id).id, mine.id)

    def test_failure_keeps_a_picture(self) -> None:
        """One that was drawn before stays."""
        file, _ = self.add(self.user_id)
        self.store.save_thumbnail(self.user_id, file.id, b"image")

        self.store.save_thumbnail(self.user_id, file.id, None)

        self.assertEqual(self.store.get_thumbnail(self.user_id, file.id), b"image")

    def test_only_of_its_content(self) -> None:
        """Equal PDFs share it, and others have none."""
        other = self.new_user().id
        mine, _ = self.add(self.user_id)
        different, _ = self.add(self.user_id, b"%PDF-different")
        theirs, _ = self.add(other)

        self.store.save_thumbnail(self.user_id, mine.id, b"image")

        self.assertEqual(self.store.get_thumbnail(other, theirs.id), b"image")
        self.assertIsNone(self.store.get_thumbnail(self.user_id, different.id))

    def test_file_of_someone_else(self) -> None:
        """Neither changed nor found."""
        other = self.new_user().id
        theirs, _ = self.add(other)

        self.store.save_thumbnail(self.user_id, theirs.id, b"image")

        self.assertIsNone(self.store.get_thumbnail(other, theirs.id))
        self.assert_refused(
            ProblemCode.NOT_FOUND, self.store.get_thumbnail, self.user_id, theirs.id
        )


class TotalsTest(FileStoreTestCase):
    """What the user's storage holds."""

    def test_only_your_own(self) -> None:
        """Files of three pages."""
        self.add(self.user_id, b"%PDF-1")
        self.add(self.user_id, b"%PDF-22")
        self.add(self.new_user().id, b"%PDF-333")

        self.assertEqual(
            self.store.storage_totals(self.user_id), StorageTotals(2, 6, 13, 0, 0, 0, 0)
        )


class PieceOwnershipTest(FileStoreTestCase):
    """The check of a download is not the only one."""

    def test_each_piece_is_read_for_the_owner(self) -> None:
        """Also the query that reads a piece filters by user."""
        theirs, _ = self.add(self.new_user().id)

        with self.assertRaises(ApplicationError) as caught:
            next(
                self.store._read_chunks(
                    self.user_id, theirs.id, ByteRange(0, theirs.size_bytes - 1)
                )
            )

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

    def test_text_extractions(self) -> None:
        """An active one keeps the file, and a finished one goes with its text."""
        file, _ = self.add(self.user_id)
        self.completed_extraction(self.user_id, file.id)
        self.assertEqual(self.count("extracted_pages"), 2)
        active = self.new_extraction(self.user_id, file.id)
        self.assert_refused(
            ProblemCode.RUN_ACTIVE, self.store.delete_file, self.user_id, file.id
        )
        PostgresTextExtractionStore(self.database).request_cancel(
            self.user_id, active.id
        )

        self.store.delete_file(self.user_id, file.id)

        self.assertEqual((self.count("runs"), self.count("extracted_pages")), (0, 0))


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
