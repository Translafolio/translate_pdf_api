"""Locks on contents."""

from psycopg2.extensions import cursor as Cursor

from translate_pdf_api.adapters.outbound.postgres.content_lock import (
    lock_all_contents,
    lock_content,
)

from ....support.database import DatabaseTestCase

_SHA256 = b"\x01" * 32


def _try(cursor: Cursor, query: str, *values: int) -> bool:
    cursor.execute(query, values)
    row = cursor.fetchone()
    return row is not None and bool(row[0])


class ContentLockTest(DatabaseTestCase):
    """What another transaction can still lock."""

    def test_one_content(self) -> None:
        """Others can lock other contents, but not all of them."""
        with self.database.transaction() as holder:
            lock_content(holder, _SHA256)
            with self.admin() as other:
                key = int.from_bytes(_SHA256[:8], signed=True)
                self.assertFalse(
                    _try(other, "SELECT pg_try_advisory_xact_lock(%s)", key)
                )
                self.assertTrue(
                    _try(other, "SELECT pg_try_advisory_xact_lock(%s)", key + 1)
                )
                self.assertFalse(
                    _try(other, "SELECT pg_try_advisory_xact_lock(%s, %s)", 1, 0)
                )

    def test_all_contents(self) -> None:
        """Nobody can lock a single one."""
        with self.database.transaction() as holder:
            lock_all_contents(holder)
            with self.admin() as other:
                self.assertFalse(
                    _try(other, "SELECT pg_try_advisory_xact_lock_shared(%s, %s)", 1, 0)
                )
