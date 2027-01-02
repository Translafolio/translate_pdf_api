"""The test database. Its tables are emptied before each test.

It needs every script of database/ applied, as the Compose project of tests/test.env
does, and is described by these variables:

    TEST_DB_PORT, TEST_DB_NAME, TEST_DB_USER, TEST_DB_PASSWORD,
    TEST_DB_ADMIN_USER, TEST_DB_ADMIN_PASSWORD
"""

import hashlib
import os
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID, uuid4, uuid7

import psycopg2
from psycopg2.extensions import connection as Connection
from psycopg2.extensions import cursor as Cursor
from psycopg2.sql import SQL, Composable, Identifier

from translate_pdf_api.adapters.outbound.postgres.database import Database
from translate_pdf_api.adapters.outbound.postgres.execution_store import (
    PostgresExecutionStore,
)
from translate_pdf_api.adapters.outbound.postgres.extraction_store import (
    PostgresTextExtractionStore,
)
from translate_pdf_api.adapters.outbound.postgres.file_store import PostgresFileStore
from translate_pdf_api.adapters.outbound.postgres.llm_store import PostgresLlmStore
from translate_pdf_api.adapters.outbound.postgres.run_store import PostgresRunStore
from translate_pdf_api.adapters.outbound.postgres.user_store import PostgresUserStore
from translate_pdf_api.application.ports import ExtractionClaim
from translate_pdf_api.domain.file import StorageQuota, StoredFile
from translate_pdf_api.domain.llm import CredentialInput, LlmCredential, LlmProvider
from translate_pdf_api.domain.run import Run, RunOptions
from translate_pdf_api.domain.text_extraction import (
    ExtractedPage,
    TextExtraction,
    TextExtractionOptions,
)
from translate_pdf_api.domain.user import User

from .factories import llm_settings

_EMPTY = """
    TRUNCATE api.users, api.file_contents, api.login_failures, api.password_reset_limits,
        public.documents, public.series CASCADE
"""


def connect(role: str = "") -> Connection:
    """Open a connection of the app, or of the role "ADMIN" or "SDK"."""
    prefix = f"TEST_DB_{role}_" if role else "TEST_DB_"
    name = os.environ["TEST_DB_NAME"]
    if not name.endswith("_test"):
        raise RuntimeError("The tests only empty a database whose name ends in _test")
    return psycopg2.connect(
        host="127.0.0.1",
        port=int(os.environ["TEST_DB_PORT"]),
        dbname=name,
        user=os.environ[f"{prefix}USER"],
        password=os.environ[f"{prefix}PASSWORD"],
    )


def open_database(port: int | None = None) -> Database:
    """Open the pool that the app would use."""
    return Database(
        host="127.0.0.1",
        port=port or int(os.environ["TEST_DB_PORT"]),
        name=os.environ["TEST_DB_NAME"],
        user=os.environ["TEST_DB_USER"],
        password=os.environ["TEST_DB_PASSWORD"],
    )


def fake_database(*rows: object) -> MagicMock:
    """A database that answers with these rows, for answers a real one never gives."""
    database = MagicMock(spec=Database)
    cursor = database.transaction.return_value.__enter__.return_value
    cursor.fetchone.side_effect = rows
    return database


def empty_database() -> None:
    """Delete every row that a test may have written."""
    connection = connect("ADMIN")
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute(_EMPTY)
    finally:
        connection.close()


@unittest.skipUnless("TEST_DB_PORT" in os.environ, "needs a test database")
class DatabaseTestCase(unittest.TestCase):
    """An empty database, and shortcuts to fill it."""

    def setUp(self) -> None:
        """Empty the tables and open a pool."""
        empty_database()
        self.database = open_database()
        self.addCleanup(self.database.close)

    @contextmanager
    def admin(self) -> Iterator[Cursor]:
        """Run statements as the owner of the tables, in one transaction."""
        connection = connect("ADMIN")
        try:
            with connection, connection.cursor() as cursor:
                yield cursor
        finally:
            connection.close()

    def value(self, query: str | Composable, *values: object) -> object:
        """Return the first column of the first row, or None."""
        with self.admin() as cursor:
            cursor.execute(query, values)
            row = cursor.fetchone()
        return None if row is None else row[0]

    def count(self, table: str) -> object:
        """Return the number of rows of a table of the API."""
        query = SQL("SELECT count(*) FROM api.{}").format(Identifier(table))
        return self.value(query)

    def cache_pdf(self, content: bytes) -> bytes:
        """Store a PDF as the SDK does, and return its cache key."""
        key = hashlib.sha256(content).digest()
        with self.admin() as cursor:
            cursor.execute(
                """
                WITH document AS (
                    INSERT INTO public.documents (file_name, file_sha256, total_pages)
                    VALUES ('document.pdf', %(key)s, 1) RETURNING id
                ), run AS (
                    INSERT INTO public.processing_runs (document_id)
                    SELECT id FROM document RETURNING id
                )
                INSERT INTO public.text2pdf_cache (
                    cache_key, run_id, settings, pdf_content, pdf_sha256, page_count
                ) SELECT %(key)s, id, '{}', %(content)s, %(key)s, 1 FROM run
                """,
                {"key": key, "content": content},
            )
        return key

    def new_user(self, name: str = "") -> User:
        """Create an account."""
        name = name or f"test-{uuid4().hex[:12]}"
        users = PostgresUserStore(self.database, MagicMock())
        return users.create_user(name, f"{name}@example.com", "unused")

    def new_file(
        self, user_id: UUID, content: bytes = b"%PDF-content", name: str = "a.pdf"
    ) -> StoredFile:
        """Store a file of two pages."""
        with tempfile.NamedTemporaryFile() as source:
            source.write(content)
            source.flush()
            file, _ = PostgresFileStore(self.database).add_file(
                user_id, name, Path(source.name), 2, StorageQuota(1024 * 1024)
            )
        return file

    def new_credential(self, user_id: UUID, name: str = "main") -> LlmCredential:
        """Store a credential without a key."""
        value = CredentialInput(
            name, LlmProvider.OLLAMA, "http://ollama:11434", True, None
        )
        store = PostgresLlmStore(self.database)
        return store.create_credential(user_id, uuid7(), value, None)

    def new_run(self, user_id: UUID, content: bytes = b"%PDF-content") -> Run:
        """Queue a run of a new file."""
        file = self.new_file(user_id, content)
        run, _ = PostgresRunStore(self.database).create_run(
            user_id, file.id, RunOptions("eng", "es-MX"), llm_settings(), 100
        )
        return run

    def completed_run(
        self, user_id: UUID, content: bytes = b"%PDF-content"
    ) -> tuple[Run, bytes]:
        """Run a new file to the end, and return the run and its result's cache key."""
        run = self.new_run(user_id, content)
        executions = PostgresExecutionStore(self.database)
        claim = executions.claim(run.id)
        if claim is None:
            self.fail("The run was not queued")
        key = self.cache_pdf(b"%PDF-result-" + content)
        executions.complete(claim, key, None, cache_hit=False)
        return run, key

    def new_extraction(self, user_id: UUID, file_id: UUID) -> TextExtraction:
        """Queue the reading of a file, without a model."""
        extraction, _ = PostgresTextExtractionStore(self.database).create_extraction(
            user_id, file_id, TextExtractionOptions("eng"), None, 100, StorageQuota(2**30)
        )
        return extraction

    def completed_extraction(self, user_id: UUID, file_id: UUID) -> TextExtraction:
        """Read a file of two pages to the end."""
        extraction = self.new_extraction(user_id, file_id)
        executions = PostgresExecutionStore(self.database)
        claim = executions.claim(extraction.id)
        if not isinstance(claim, ExtractionClaim):
            self.fail("The extraction was not queued")
        pages = (ExtractedPage(1, "one"), ExtractedPage(2, "two"))
        executions.complete_extraction(claim, pages, self.sdk_run(), cache_hit=False)
        return PostgresTextExtractionStore(self.database).get_extraction(
            user_id, extraction.id
        )

    def sdk_run(self) -> int:
        """Store a processing run as the SDK does, and return its ID."""
        with self.admin() as cursor:
            cursor.execute(
                """
                WITH document AS (
                    INSERT INTO public.documents (file_name, file_sha256, total_pages)
                    VALUES ('document.pdf', %s, 1) RETURNING id
                )
                INSERT INTO public.processing_runs (document_id)
                SELECT id FROM document RETURNING id
                """,
                (uuid4().bytes * 2,),
            )
            row = cursor.fetchone()
        if row is None:
            self.fail("The database did not return the run")
        return int(row[0])
