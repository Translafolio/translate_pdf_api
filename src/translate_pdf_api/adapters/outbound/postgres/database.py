"""Pooled PostgreSQL connections."""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import BoundedSemaphore

import psycopg2
from psycopg2.extensions import connection as Connection
from psycopg2.extensions import cursor as Cursor
from psycopg2.extras import register_uuid
from psycopg2.pool import ThreadedConnectionPool

from ....domain.errors import ApplicationError, ProblemCode

logger = logging.getLogger(__name__)

_MAX_CONNECTIONS = 10

# The library's type hints leave this function's signature out.
_register_uuid: Callable[[], object] = register_uuid


class Database:
    """Run short transactions on a shared pool of connections."""

    def __init__(
        self, *, host: str, port: int, name: str, user: str, password: str
    ) -> None:
        _register_uuid()
        self._pool = ThreadedConnectionPool(
            0,
            _MAX_CONNECTIONS,
            host=host,
            port=port,
            dbname=name,
            user=user,
            password=password,
            connect_timeout=10,
            application_name="translate_pdf_api",
            options="-c timezone=UTC",
        )
        # The pool raises when it is empty; waiting for a turn is better.
        self._slots = BoundedSemaphore(_MAX_CONNECTIONS)

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        """Lend a connection: commit when the block ends, or roll back on an error.

        Raises an ApplicationError with UNAVAILABLE when the database can't be used.
        """
        with self._slots:
            connection: Connection | None = None
            broken = False
            try:
                connection = self._pool.getconn()
                with connection:
                    yield connection
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as error:
                broken = True
                # The message can name hosts and values, so only its kind is logged.
                logger.error("Database unavailable error: %s", type(error).__name__)
                raise ApplicationError(
                    ProblemCode.UNAVAILABLE, "Try again later"
                ) from None
            finally:
                if connection is not None:
                    self._pool.putconn(
                        connection, close=broken or bool(connection.closed)
                    )

    @contextmanager
    def transaction(self) -> Iterator[Cursor]:
        """Run statements in one transaction."""
        with self.connection() as connection, connection.cursor() as cursor:
            yield cursor

    def is_available(self) -> bool:
        """Tell whether the database answers."""
        try:
            with self.transaction() as cursor:
                cursor.execute("SELECT 1")
        except ApplicationError:
            return False
        return True

    def close(self) -> None:
        """Close every connection."""
        self._pool.closeall()
