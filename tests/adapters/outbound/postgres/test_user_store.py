"""Accounts, failed sign-ins and sessions."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, Mock
from uuid import uuid7

from psycopg2.extensions import connection as Connection

from translate_pdf_api.adapters.outbound.postgres.extraction_store import (
    PostgresTextExtractionStore,
)
from translate_pdf_api.adapters.outbound.postgres.folder_store import (
    PostgresFolderStore,
)
from translate_pdf_api.adapters.outbound.postgres.user_store import PostgresUserStore
from translate_pdf_api.application.ports import UserStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.user import LoginRecord, Session, login_delay

from ....support.database import DatabaseTestCase, fake_database
from ....support.models import ModelTestCase

_MEMORY = timedelta(days=1)


class UserStoreTestCase(DatabaseTestCase):
    """A store that records which caches it deletes."""

    def setUp(self) -> None:
        """Create the store."""
        super().setUp()
        self.delete_cache = Mock()
        self.store = PostgresUserStore(self.database, self.delete_cache)

    def assert_code(self, code: ProblemCode, caught: ApplicationError) -> None:
        """Check the code of a refusal."""
        self.assertEqual(caught.code, code)

    def session(self, lifetime: timedelta = timedelta(days=1)) -> Session:
        """A session of a new user."""
        user = self.new_user()
        token = uuid7().bytes * 2
        return Session(user.id, token, datetime.now(UTC) + lifetime)


class AccountTest(UserStoreTestCase):
    """Creating and reading."""

    def test_create_and_get(self) -> None:
        """What is stored comes back."""
        user = self.store.create_user("Name", "a@example.com", "hash")

        self.assertEqual(self.store.get_user(user.id), user)
        self.assertEqual((user.username, user.email), ("Name", "a@example.com"))
        self.assertEqual(
            self.store.find_login("nAME"), LoginRecord(user.id, "hash")
        )
        self.assertIsNone(self.store.find_login("other"))

    def test_taken(self) -> None:
        """Names and emails are unique, whatever their case."""
        self.store.create_user("name", "a@example.com", "hash")
        cases = {
            ProblemCode.USERNAME_TAKEN: ("NAME", "b@example.com"),
            ProblemCode.EMAIL_TAKEN: ("other", "A@example.com"),
        }
        for code, (username, email) in cases.items():
            with self.subTest(code=code):
                with self.assertRaises(ApplicationError) as caught:
                    self.store.create_user(username, email, "hash")
                self.assert_code(code, caught.exception)

    def test_unknown_user(self) -> None:
        """Not found."""
        with self.assertRaises(ApplicationError) as caught:
            self.store.get_user(uuid7())

        self.assert_code(ProblemCode.NOT_FOUND, caught.exception)


class LoginAttemptTest(UserStoreTestCase):
    """Counting failures and blocking."""

    def _attempt(self, *, failed: bool = True, name: str = "name") -> datetime | None:
        return self.store.record_login_attempt(
            name, failed=failed, delay=login_delay, memory=_MEMORY
        )

    def _failures(self) -> object:
        return self.value("SELECT failures FROM api.login_failures")

    def test_blocks_after_the_free_attempts(self) -> None:
        """The fifth failure blocks, also for a right password."""
        for _ in range(5):
            self.assertIsNone(self._attempt())
        blocked_until = self.store.login_blocked_until("NAME")

        self.assertIsNotNone(blocked_until)
        self.assertEqual(self._attempt(failed=True), blocked_until)
        self.assertEqual(self._attempt(failed=False), blocked_until)
        self.assertEqual(self._failures(), 5)

    def test_not_blocked_before(self) -> None:
        """No block is stored for no delay."""
        for _ in range(4):
            self._attempt()

        self.assertIsNone(self.store.login_blocked_until("name"))
        self.assertIsNone(
            self.value("SELECT locked_until FROM api.login_failures")
        )

    def test_success_counts_nothing(self) -> None:
        """A name without failures gets no row."""
        self.assertIsNone(self._attempt(failed=False))

        self.assertIsNone(self._failures())

    def test_success_of_a_name_with_failures(self) -> None:
        """The row is left for the session to clear."""
        self._attempt()

        self.assertIsNone(self._attempt(failed=False))

        self.assertEqual(self._failures(), 1)

    def test_old_failures_are_forgotten(self) -> None:
        """A day after the last one."""
        self._attempt()
        self._attempt(name="other")
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.login_failures SET failed_at = failed_at - %s",
                (_MEMORY * 2,),
            )

        self._attempt()

        self.assertEqual(self.value("SELECT sum(failures) FROM api.login_failures"), 1)

    def test_cleared_by_a_new_account_and_a_session(self) -> None:
        """Failures from before don't count."""
        self._attempt()
        user = self.store.create_user("name", "a@example.com", "hash")
        self.assertIsNone(self._failures())

        self._attempt()
        self.store.create_session(
            Session(user.id, b"a" * 32, datetime.now(UTC) + timedelta(days=1)), "hash"
        )

        self.assertIsNone(self._failures())


class SessionTest(UserStoreTestCase):
    """Sessions come and go."""

    def test_find_and_delete(self) -> None:
        """By the hash of the token."""
        session = self.session()
        self.store.create_session(session, "unused")

        self.assertEqual(self.store.find_session(session.token_sha256), session)
        self.store.delete_session(session.token_sha256)

        self.assertIsNone(self.store.find_session(session.token_sha256))

    def test_expired(self) -> None:
        """Not found, and deleted when the next one is created."""
        session = self.session()
        self.store.create_session(session, "unused")
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.sessions SET created_at = created_at - interval '2 days',"
                " expires_at = CURRENT_TIMESTAMP - interval '1 day'"
            )

        self.assertIsNone(self.store.find_session(session.token_sha256))
        self.store.create_session(self.session(), "unused")

        self.assertEqual(self.value("SELECT count(*) FROM api.sessions"), 1)

    def test_delete_all(self) -> None:
        """Those of someone else stay."""
        first, theirs = self.session(), self.session()
        second = replace(first, token_sha256=b"b" * 32)
        for session in (first, second, theirs):
            self.store.create_session(session, "unused")

        self.store.delete_sessions(first.user_id)

        self.assertIsNone(self.store.find_session(first.token_sha256))
        self.assertIsNone(self.store.find_session(second.token_sha256))
        self.assertEqual(self.store.find_session(theirs.token_sha256), theirs)


class ChangePasswordTest(UserStoreTestCase):
    """A new hash, and the end of the other sessions."""

    def setUp(self) -> None:
        """An account that is signed in twice."""
        super().setUp()
        self.user = self.store.create_user("name", "a@example.com", "old")
        expires_at = datetime.now(UTC) + timedelta(days=1)
        self.current = Session(self.user.id, b"a" * 32, expires_at)
        self.other = Session(self.user.id, b"b" * 32, expires_at)
        self.theirs = self.session()
        self.store.create_session(self.current, "old")
        self.store.create_session(self.other, "old")
        self.store.create_session(self.theirs, "unused")

    def test_other_sessions_end(self) -> None:
        """The current one goes on, and so do those of someone else."""
        self.assertTrue(self.store.change_password(self.current, "old", "new"))

        self.assertEqual(
            self.store.find_login("name"), LoginRecord(self.user.id, "new")
        )
        self.assertIsNone(self.store.find_session(self.other.token_sha256))
        for session in (self.current, self.theirs):
            self.assertEqual(self.store.find_session(session.token_sha256), session)

    def test_changed_meanwhile(self) -> None:
        """Nothing changes when the checked hash is no longer the stored one."""
        self.assertFalse(self.store.change_password(self.current, "older", "new"))

        self.assertEqual(
            self.store.find_login("name"), LoginRecord(self.user.id, "old")
        )
        self.assertIsNotNone(self.store.find_session(self.other.token_sha256))

    def test_no_session_for_the_old_password(self) -> None:
        """A sign-in that checked the old one before the change comes too late."""
        self.store.change_password(self.current, "old", "new")
        late = replace(self.other, token_sha256=b"c" * 32)

        self.assertFalse(self.store.create_session(late, "old"))
        self.assertIsNone(self.store.find_session(late.token_sha256))
        self.assertTrue(self.store.create_session(late, "new"))


class DeleteUserTest(UserStoreTestCase):
    """An account takes all it owns with it."""

    def test_everything_goes(self) -> None:
        """Shared contents stay while someone else has them."""
        user, other = self.new_user("first"), self.new_user("second")
        own = self.new_file(user.id, b"%PDF-own")
        self.new_file(user.id, b"%PDF-shared")
        self.new_file(other.id, b"%PDF-shared")
        self.new_credential(user.id)
        folders = PostgresFolderStore(self.database)
        folder = folders.create_folder(user.id, "folder", 10)
        folders.move_file(user.id, own.id, folder.id)
        self.store.record_login_attempt(
            "first", failed=True, delay=login_delay, memory=_MEMORY
        )

        self.store.delete_user(user.id)

        for table, left in (
            ("users", 1),
            ("files", 1),
            ("folders", 0),
            ("file_contents", 1),
            ("llm_credentials", 0),
            ("login_failures", 0),
        ):
            with self.subTest(table=table):
                self.assertEqual(self.count(table), left)
        connection, user_id = self.delete_cache.call_args.args
        self.assertIsInstance(connection, Connection)
        self.assertEqual(user_id, user.id)

    def test_active_run(self) -> None:
        """Nothing is deleted."""
        user = self.new_user()
        self.new_run(user.id)

        with self.assertRaises(ApplicationError) as caught:
            self.store.delete_user(user.id)

        self.assert_code(ProblemCode.RUN_ACTIVE, caught.exception)
        self.assertEqual(self.value("SELECT count(*) FROM api.files"), 1)
        self.delete_cache.assert_not_called()

    def test_text_extractions(self) -> None:
        """An active one keeps the account, and a finished one goes with its text."""
        user = self.new_user()
        file = self.new_file(user.id)
        self.completed_extraction(user.id, file.id)
        active = self.new_extraction(user.id, file.id)
        with self.assertRaises(ApplicationError) as caught:
            self.store.delete_user(user.id)
        self.assert_code(ProblemCode.RUN_ACTIVE, caught.exception)
        PostgresTextExtractionStore(self.database).request_cancel(user.id, active.id)

        self.store.delete_user(user.id)

        self.assertEqual((self.count("runs"), self.count("extracted_pages")), (0, 0))

    def test_active_run_of_someone_else(self) -> None:
        """Theirs doesn't keep you from leaving."""
        user, other = self.new_user(), self.new_user()
        self.new_run(other.id)

        self.store.delete_user(user.id)

        self.assertEqual(self.count("users"), 1)

    def test_failure_of_the_cache_keeps_the_account(self) -> None:
        """One transaction: all or nothing."""
        user = self.new_user()
        self.delete_cache.side_effect = RuntimeError

        with self.assertRaises(RuntimeError):
            self.store.delete_user(user.id)

        self.assertEqual(self.value("SELECT count(*) FROM api.users"), 1)

    def test_already_gone(self) -> None:
        """Deleting twice does no harm."""
        self.store.delete_user(uuid7())


class ImpossibleAnswerTest(ModelTestCase):
    """Answers that a working database never gives."""

    def test_no_new_user(self) -> None:
        """An account that can't be returned is an error."""
        store = PostgresUserStore(fake_database(None), Mock())

        with self.assertRaises(RuntimeError):
            store.create_user("name", "a@example.com", "hash")

    def test_session_of_a_vanished_user(self) -> None:
        """There is no account to save it for."""
        store = PostgresUserStore(fake_database(None), MagicMock())

        saved = store.create_session(
            Session(uuid7(), b"a" * 32, datetime.now(UTC)), "hash"
        )

        self.assertFalse(saved)

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(PostgresUserStore, UserStore)
