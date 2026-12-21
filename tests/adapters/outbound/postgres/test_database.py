"""The pool of connections."""

from psycopg2.pool import PoolError

from translate_pdf_api.adapters.outbound.postgres import database
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode

from ....support.database import DatabaseTestCase, open_database

_COUNT = "SELECT count(*) FROM api.users"
_INSERT = """
    INSERT INTO api.users (username, email, password_hash)
    VALUES ('name', 'a@example.com', 'x')
"""


class DatabaseTest(DatabaseTestCase):
    """Commit, rollback and outages."""

    def test_commits(self) -> None:
        """A block that ends is saved."""
        with self.database.transaction() as cursor:
            cursor.execute(_INSERT)

        self.assertEqual(self.value(_COUNT), 1)

    def test_rolls_back(self) -> None:
        """A block that raises saves nothing."""
        with self.assertRaises(KeyError), self.database.transaction() as cursor:
            cursor.execute(_INSERT)
            raise KeyError

        self.assertEqual(self.value(_COUNT), 0)

    def test_session_settings(self) -> None:
        """Times are in UTC, and the app names itself."""
        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT current_setting('TimeZone'), "
                "current_setting('application_name')"
            )
            row = cursor.fetchone()

        self.assertEqual(row, ("UTC", "translate_pdf_api"))

    def test_available(self) -> None:
        """A database that answers."""
        self.assertTrue(self.database.is_available())

    def test_unreachable(self) -> None:
        """Only the kind of the error is logged."""
        broken = open_database(port=1)
        self.addCleanup(broken.close)

        with self.assertLogs(database.logger, "ERROR") as logs:
            self.assertFalse(broken.is_available())

        self.assertEqual(
            logs.records[0].getMessage(), "Database unavailable error: OperationalError"
        )

    def test_closed_pool(self) -> None:
        """No connection was borrowed, so none is returned."""
        closed = open_database()
        closed.close()

        with self.assertRaises(PoolError), closed.transaction():
            self.fail("Connected")

    def test_lost_connection(self) -> None:
        """It is thrown away, and the next transaction gets a new one."""
        with (
            self.assertLogs(database.logger, "ERROR"),
            self.assertRaises(ApplicationError) as caught,
            self.database.connection() as connection,
        ):
            connection.close()

        self.assertEqual(caught.exception.code, ProblemCode.UNAVAILABLE)
        self.assertTrue(self.database.is_available())

    def test_more_blocks_than_connections(self) -> None:
        """Connections are returned, so the pool never runs out."""
        for _ in range(25):
            with self.database.transaction() as cursor:
                cursor.execute("SELECT 1")
