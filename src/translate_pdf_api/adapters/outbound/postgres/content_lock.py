"""Locks that keep uploads and deletions of the same content apart."""

from psycopg2.extensions import cursor as Cursor

# Held by everyone who locks a single content. The two numbers are in a key space of
# their own, so they can't meet a content's key.
_ALL_CONTENTS = (1, 0)


def lock_content(cursor: Cursor, sha256: bytes) -> None:
    """Lock one content until the commit."""
    cursor.execute("SELECT pg_advisory_xact_lock_shared(%s, %s)", _ALL_CONTENTS)
    key = int.from_bytes(sha256[:8], signed=True)
    cursor.execute("SELECT pg_advisory_xact_lock(%s)", (key,))


def lock_all_contents(cursor: Cursor) -> None:
    """Lock every content until the commit.

    One lock for each would fill PostgreSQL's lock table when there are thousands.
    """
    cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", _ALL_CONTENTS)
