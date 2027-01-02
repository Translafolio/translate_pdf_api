"""database/10_api_schema.sql: tables, constraints, types and privileges.

The stores rely on every one of them, and a fresh database is the only way to change
them, so a change to the script has to be made here too.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid7

from psycopg2.errors import (
    CheckViolation,
    ForeignKeyViolation,
    InsufficientPrivilege,
    UniqueViolation,
)
from psycopg2.sql import SQL, Identifier

from translate_pdf_api.domain.file import MAX_THUMBNAIL_BYTES
from translate_pdf_api.domain.llm import LlmProvider, LlmStep
from translate_pdf_api.domain.run import (
    RunErrorCause,
    RunEventType,
    RunKind,
    RunStatus,
    RunStepName,
)
from translate_pdf_api.domain.text_extraction import MAX_PAGE_TEXT_LENGTH

from ..support.database import DatabaseTestCase, connect

# Each column as "type", with "?" when it may be null and "=" when it has a default.
_COLUMNS = {
    "edited_results": {
        "run_id": "uuid",
        "content": "bytea",
        "size_bytes": "int4",
        "used_at": "timestamptz=",
    },
    "extracted_pages": {
        "run_id": "uuid",
        "page": "int4",
        "text": "text",
        "size_bytes": "int4",
    },
    "file_contents": {
        "sha256": "bytea",
        "content": "bytea",
        "size_bytes": "int4",
        "page_count": "int4",
        "created_at": "timestamptz=",
    },
    "files": {
        "id": "uuid=",
        "owner_id": "uuid",
        "name": "varchar(255)",
        "content_sha256": "bytea",
        "folder_id": "uuid?",
        "thumbnail": "bytea?",
        "thumbnail_failed": "bool=",
        "created_at": "timestamptz=",
    },
    "folders": {
        "id": "uuid=",
        "user_id": "uuid",
        "name": "citext",
        "created_at": "timestamptz=",
    },
    "llm_credentials": {
        "id": "uuid=",
        "user_id": "uuid",
        "name": "varchar(100)",
        "provider": "llm_provider",
        "base_url": "varchar(2048)?",
        "verify_tls": "bool=",
        "api_key_ciphertext": "bytea?",
        "api_key_nonce": "bytea?",
        "api_key_last_four": "varchar(4)?",
        "created_at": "timestamptz=",
        "updated_at": "timestamptz=",
    },
    "llm_settings": {
        "user_id": "uuid",
        "step": "llm_step",
        "credential_id": "uuid",
        "model": "varchar(80)",
        "context_window_tokens": "int4?",
        "max_output_tokens": "int4?",
    },
    "login_failures": {
        "username_sha256": "bytea",
        "failures": "int4=",
        "locked_until": "timestamptz?",
        "failed_at": "timestamptz=",
    },
    "run_edits": {
        "run_id": "uuid",
        "block_id": "uuid",
        "translated_text": "text",
        "added_page": "int4?",
        "x": "float8?",
        "y": "float8?",
        "width": "float8?",
        "height": "float8?",
        "background_enabled": "bool?",
        "background_color": "text?",
        "background_opacity": "float8?",
        "text_opacity": "float8?",
        "font_size": "float8?",
        "show_original": "bool?",
    },
    "run_edit_history": {
        "id": "uuid=",
        "run_id": "uuid",
        "block_id": "uuid",
        "translated_text": "text",
        "replaced_at": "timestamptz=",
    },
    "run_events": {
        "run_id": "uuid",
        "sequence": "int4",
        "type": "run_event_type",
        "step": "run_step?",
        "page": "int4?",
        "completed_pages": "int4?",
        "cached_pages": "int4?",
        "total_pages": "int4?",
        "error_code": "varchar(50)?",
        "created_at": "timestamptz=",
        "published_at": "timestamptz?",
    },
    "runs": {
        "id": "uuid=",
        "file_id": "uuid",
        "kind": "run_kind=",
        "status": "run_status=",
        "options": "jsonb",
        "llm_settings": "jsonb",
        "attempts": "int4=",
        "lost_workers": "int2=",
        "cancel_requested": "bool=",
        "heartbeat_at": "timestamptz?",
        "sdk_run_id": "int8?",
        "result_cache_key": "bytea?",
        "cache_hit": "bool?",
        "error_code": "varchar(50)?",
        "error_cause": "varchar(30)?",
        "provider_diagnostic": "jsonb?",
        "rendering": "bool=",
        "render_pages": "_int4?",
        "created_at": "timestamptz=",
        "started_at": "timestamptz?",
        "finished_at": "timestamptz?",
    },
    "sessions": {
        "token_sha256": "bytea",
        "user_id": "uuid",
        "created_at": "timestamptz=",
        "expires_at": "timestamptz",
    },
    "password_resets": {
        "user_id": "uuid",
        "token_sha256": "bytea",
        "created_at": "timestamptz=",
        "expires_at": "timestamptz",
    },
    "password_reset_limits": {
        "key_sha256": "bytea",
        "window_started_at": "timestamptz=",
        "attempts": "int4=",
    },
    "token_usage": {
        # The identity column has no default of its own.
        "id": "int8",
        "user_id": "uuid",
        "run_id": "uuid?",
        "step": "llm_step",
        "provider": "llm_provider",
        "model": "varchar(80)",
        "used_on": "date=",
        "prompt_tokens": "int8",
        "completion_tokens": "int8",
        "calls": "int4",
        "unreported_calls": "int4",
    },
    "users": {
        "id": "uuid=",
        "username": "citext",
        "email": "citext",
        "password_hash": "varchar(255)",
        "created_at": "timestamptz=",
    },
}

# Named constraints, apart from primary and foreign keys that keep their default name.
_CONSTRAINTS = [
    "chk_edited_result_header",
    "chk_extracted_page",
    "chk_extracted_text",
    "chk_file_content_header",
    "chk_file_content_pages",
    "chk_file_content_sha256_len",
    "chk_file_name",
    "chk_file_name_direction",
    "chk_file_thumbnail",
    "chk_file_thumbnail_failed",
    "chk_folder_name",
    "chk_llm_credential_ciphertext_len",
    "chk_llm_credential_key",
    "chk_llm_credential_name",
    "chk_llm_credential_nonce_len",
    "chk_llm_credential_ollama",
    "chk_llm_credential_tls",
    "chk_llm_setting_context",
    "chk_llm_setting_model",
    "chk_llm_setting_output",
    "chk_llm_setting_room",
    "chk_login_failure_name_len",
    "chk_login_failures",
    "chk_password_reset_expiry",
    "chk_password_reset_limit_attempts",
    "chk_password_reset_limit_key",
    "chk_password_reset_token",
    "chk_run_attempts",
    "chk_run_cache_hit",
    "chk_run_diagnostic",
    "chk_run_edit_background_color",
    "chk_run_edit_background_opacity",
    "chk_run_edit_bbox",
    "chk_run_edit_font_size",
    "chk_run_edit_page",
    "chk_run_edit_text",
    "chk_run_edit_text_opacity",
    "chk_run_error",
    "chk_run_error_cause",
    "chk_run_event_counts",
    "chk_run_event_page",
    "chk_run_event_sequence",
    "chk_run_event_step",
    "chk_run_finished",
    "chk_run_heartbeat",
    "chk_run_kind",
    "chk_run_llm_settings",
    "chk_run_lost_workers",
    "chk_run_options",
    "chk_run_render_pages",
    "chk_run_rendering",
    "chk_session_expiry",
    "chk_session_token_len",
    "chk_token_usage_counts",
    "chk_token_usage_step",
    "chk_user_email",
    "chk_user_username",
    "fk_file_folder",
    "fk_llm_setting_credential",
    "uq_file_content_owner",
    "uq_folder_name",
    "uq_folder_owner",
    "uq_llm_credential_name",
    "uq_llm_credential_owner",
    "uq_token_usage",
    "uq_user_email",
    "uq_user_username",
]

_INDEXES = [
    "idx_edited_result_use",
    "idx_file_folder",
    "idx_file_owner",
    "idx_llm_setting_credential",
    "idx_login_failure_age",
    "idx_password_reset_limit_age",
    "idx_run_edit_history_block",
    "idx_run_event_unpublished",
    "idx_run_file",
    "idx_run_result",
    "idx_run_sdk_run",
    "idx_run_unfinished",
    "idx_session_expiry",
    "idx_session_user",
    "idx_token_usage_user",
]

_PRIVILEGES = {
    "edited_results": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "extracted_pages": ["INSERT", "SELECT"],
    "file_contents": ["DELETE", "INSERT", "SELECT"],
    "files": ["DELETE", "INSERT", "SELECT"],
    "folders": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "llm_credentials": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "llm_settings": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "login_failures": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "password_reset_limits": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "password_resets": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "run_edits": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "run_edit_history": ["DELETE", "INSERT", "SELECT"],
    "run_events": ["INSERT", "SELECT"],
    "runs": ["DELETE", "INSERT", "SELECT", "UPDATE"],
    "sessions": ["DELETE", "INSERT", "SELECT"],
    "token_usage": ["INSERT", "SELECT", "UPDATE"],
    "users": ["DELETE", "INSERT", "SELECT", "UPDATE"],
}


class ShapeTest(DatabaseTestCase):
    """What exists in the api schema."""

    def _rows(self, query: str) -> list[tuple[object, ...]]:
        with self.admin() as cursor:
            cursor.execute(query)
            return cursor.fetchall()

    def test_columns(self) -> None:
        """Every table and column, with its type."""
        found: dict[object, dict[object, str]] = {}
        for table, column, kind, length, nullable, default in self._rows(
            """
            SELECT table_name, column_name, udt_name, character_maximum_length,
                   is_nullable, column_default
            FROM information_schema.columns WHERE table_schema = 'api'
            ORDER BY table_name, ordinal_position
            """
        ):
            suffix = "?" if nullable == "YES" else ""
            suffix += "" if default is None else "="
            size = "" if length is None else f"({length})"
            found.setdefault(table, {})[column] = f"{kind}{size}{suffix}"

        self.assertEqual(found, _COLUMNS)

    def test_constraints(self) -> None:
        """Every rule that the database enforces."""
        names = self._rows(
            """
            SELECT conname FROM pg_constraint
            WHERE connamespace = 'api'::regnamespace AND conname ~ '^(chk|uq|fk)_'
            ORDER BY conname
            """
        )

        self.assertEqual([row[0] for row in names], _CONSTRAINTS)

    def test_indexes(self) -> None:
        """Every index beyond the keys."""
        names = self._rows(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'api'"
            " AND indexname LIKE 'idx\\_%' ORDER BY indexname"
        )

        self.assertEqual([row[0] for row in names], _INDEXES)

    def test_types_match_the_domain(self) -> None:
        """Each value of the code can be stored."""
        cases = {
            "llm_provider": [value.value for value in LlmProvider],
            "llm_step": ["default", *(value.value for value in LlmStep)],
            "run_kind": [value.value for value in RunKind],
            "run_status": [value.value for value in RunStatus],
            "run_event_type": [value.value for value in RunEventType],
            "run_step": [value.value for value in RunStepName],
        }
        for name, values in cases.items():
            with self.subTest(type=name):
                query = SQL("SELECT enum_range(NULL::api.{})::text[]")
                found = self.value(query.format(Identifier(name)))
                self.assertEqual(found, values)

    def test_privileges_of_the_app(self) -> None:
        """No more than the stores need."""
        found: dict[object, list[object]] = {}
        for table, privilege in self._rows(
            """
            SELECT table_name, privilege_type FROM information_schema.role_table_grants
            WHERE table_schema = 'api' AND grantee = 'translator'
            ORDER BY table_name, privilege_type
            """
        ):
            found.setdefault(table, []).append(privilege)

        self.assertEqual(found, _PRIVILEGES)

    def test_events_only_change_when_sent(self) -> None:
        """The app may only write published_at."""
        columns = self._rows(
            """
            SELECT column_name FROM information_schema.column_privileges
            WHERE table_schema = 'api' AND table_name = 'run_events'
                AND grantee = 'translator' AND privilege_type = 'UPDATE'
            """
        )

        self.assertEqual(columns, [("published_at",)])

    def test_files_only_move(self) -> None:
        """The app may write nothing else of a file."""
        columns = self._rows(
            """
            SELECT column_name FROM information_schema.column_privileges
            WHERE table_schema = 'api' AND table_name = 'files'
                AND grantee = 'translator' AND privilege_type = 'UPDATE'
            ORDER BY column_name
            """
        )

        self.assertEqual(
            columns, [("folder_id",), ("thumbnail",), ("thumbnail_failed",)]
        )

    def test_contents_never_change(self) -> None:
        """The app may write nothing of a stored PDF."""
        columns = self._rows(
            """
            SELECT column_name FROM information_schema.column_privileges
            WHERE table_schema = 'api' AND table_name = 'file_contents'
                AND grantee = 'translator' AND privilege_type = 'UPDATE'
            """
        )

        self.assertEqual(columns, [])
        self.new_file(self.new_user().id)
        for column in _COLUMNS["file_contents"]:
            query = SQL("UPDATE api.file_contents SET {} = DEFAULT")
            with (
                self.subTest(column=column), self.assertRaises(InsufficientPrivilege),
                self.database.transaction() as cursor,
            ):
                cursor.execute(query.format(Identifier(column)))

    def test_sdk_role_sees_nothing_of_the_api(self) -> None:
        """Its processes parse untrusted PDFs."""
        connection = connect("SDK")
        self.addCleanup(connection.close)
        with self.assertRaises(InsufficientPrivilege), connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM api.users")

    def test_login_key(self) -> None:
        """Names are compared as citext does."""
        self.assertEqual(
            self.value("SELECT api.login_key('NaMe') = api.login_key('name')"), True
        )
        self.assertEqual(self.value("SELECT length(api.login_key('name'))"), 32)


class ConstraintTest(DatabaseTestCase):
    """What the database refuses, even if the code asked for it."""

    def setUp(self) -> None:
        """One row in every table."""
        super().setUp()
        user = self.new_user("first")
        self.user_id = user.id
        self.credential_id = self.new_credential(user.id).id
        run_id = self.new_run(user.id).id
        with self.admin() as cursor:
            cursor.execute(
                "INSERT INTO api.run_edits (run_id, block_id, translated_text)"
                " VALUES (%s, %s, 'text')",
                (run_id, uuid7()),
            )
            cursor.execute(
                "INSERT INTO api.edited_results (run_id, content) VALUES (%s, %s)",
                (run_id, b"%PDF-edited"),
            )
            cursor.execute(
                "INSERT INTO api.extracted_pages (run_id, page, text)"
                " VALUES (%s, 1, '')",
                (run_id,),
            )
            cursor.execute(
                "INSERT INTO api.llm_settings (user_id, step, credential_id, model)"
                " VALUES (%s, 'default', %s, 'm')",
                (self.user_id, self.credential_id),
            )
            cursor.execute(
                "INSERT INTO api.sessions (token_sha256, user_id, expires_at)"
                " VALUES (%s, %s, %s)",
                (b"a" * 32, self.user_id, datetime.now(UTC) + timedelta(days=1)),
            )
            cursor.execute(
                "INSERT INTO api.login_failures (username_sha256) VALUES (%s)",
                (b"a" * 32,),
            )
            cursor.execute(
                "INSERT INTO api.folders (user_id, name) VALUES (%s, 'folder')",
                (self.user_id,),
            )
            cursor.execute("UPDATE api.files SET folder_id = d.id FROM api.folders d")
            cursor.execute(
                "INSERT INTO api.token_usage (user_id, run_id, step, provider, model,"
                " prompt_tokens, completion_tokens, calls, unreported_calls)"
                " VALUES (%s, %s, 'ocr', 'openai', 'm', 1, 1, 1, 0)",
                (self.user_id, run_id),
            )

    def assert_violates(self, table: str, changes: dict[str, str]) -> None:
        """Check that no row of a table takes any of these assignments."""
        for constraint, assignment in changes.items():
            with self.subTest(constraint=constraint):
                with self.assertRaises(CheckViolation) as caught, self.admin() as cursor:
                    query = SQL("UPDATE api.{} SET {}")
                    cursor.execute(query.format(Identifier(table), SQL(assignment)))
                self.assertEqual(caught.exception.diag.constraint_name, constraint)

    def test_users(self) -> None:
        """The same rules as the contract."""
        self.assert_violates(
            "users",
            {
                "chk_user_email": "email = 'no-at-sign'",
                "chk_user_username": "username = 'ab'",
            },
        )

    def test_sessions_and_failures(self) -> None:
        """Hashes of 32 bytes, and sensible times."""
        self.assert_violates(
            "sessions",
            {
                "chk_session_token_len": "token_sha256 = 'short'",
                "chk_session_expiry": "expires_at = created_at",
            },
        )
        self.assert_violates(
            "login_failures",
            {
                "chk_login_failure_name_len": "username_sha256 = 'short'",
                "chk_login_failures": "failures = -1",
            },
        )

    def test_credentials(self) -> None:
        """Endpoints that work, and keys that are whole."""
        key = "api_key_ciphertext = {}, api_key_nonce = {}, api_key_last_four = 'a'"
        nonce = "decode(repeat('00', 12), 'hex')"
        cipher = "decode(repeat('00', 17), 'hex')"
        self.assert_violates(
            "llm_credentials",
            {
                "chk_llm_credential_name": "name = '  '",
                "chk_llm_credential_tls": "verify_tls = FALSE, base_url = NULL,"
                " provider = 'openai'",
                "chk_llm_credential_ollama": "base_url = NULL",
                "chk_llm_credential_key": "api_key_last_four = 'a'",
                "chk_llm_credential_ciphertext_len": key.format("'a'", nonce),
                "chk_llm_credential_nonce_len": key.format(cipher, "'a'"),
            },
        )

    def test_settings(self) -> None:
        """A model, and token counts in range."""
        self.assert_violates(
            "llm_settings",
            {
                "chk_llm_setting_model": "model = ' '",
                "chk_llm_setting_context": "context_window_tokens = 0",
                "chk_llm_setting_output": "max_output_tokens = 100000001",
                "chk_llm_setting_room": "context_window_tokens = 5,"
                " max_output_tokens = 5",
            },
        )

    def test_files(self) -> None:
        """PDFs within the page limit, and names that can't disguise themselves."""
        self.assert_violates(
            "file_contents",
            {
                "chk_file_content_sha256_len": "sha256 = 'short'",
                "chk_file_content_header": "content = 'text'",
                "chk_file_content_pages": "page_count = 1501",
            },
        )
        self.assert_violates(
            "files",
            {
                "chk_file_name": "name = ' ..'",
                "chk_file_name_direction": "name = U&'a\\202Eb'",
                "chk_file_thumbnail": "thumbnail = ''",
                "chk_file_thumbnail_failed": "thumbnail_failed = TRUE,"
                " thumbnail = 'image'",
            },
        )

    def test_folders(self) -> None:
        """Names as the contract wants them."""
        for name in ("''", "' a'", "'a '", "repeat('a', 61)", "E'a\\nb'"):
            with self.subTest(name=name):
                self.assert_violates("folders", {"chk_folder_name": f"name = {name}"})

    def test_token_usage(self) -> None:
        """Counts of a real step."""
        for changes in (
            {"chk_token_usage_step": "step = 'default'"},
            {"chk_token_usage_counts": "prompt_tokens = -1"},
            {"chk_token_usage_counts": "completion_tokens = -1"},
            {"chk_token_usage_counts": "unreported_calls = -1"},
            {"chk_token_usage_counts": "unreported_calls = 2"},
        ):
            self.assert_violates("token_usage", changes)

    def test_thumbnail_size(self) -> None:
        """The same limit as the code's."""
        image = "thumbnail = decode(repeat('00', {}), 'hex')"
        self.assert_violates(
            "files",
            {"chk_file_thumbnail": image.format(MAX_THUMBNAIL_BYTES + 1)},
        )
        for size in (1, MAX_THUMBNAIL_BYTES):
            with self.subTest(size=size), self.admin() as cursor:
                query = SQL("UPDATE api.files SET {}")
                cursor.execute(query.format(SQL(image.format(size))))
                self.assertEqual(cursor.rowcount, 1)

    def test_error_causes(self) -> None:
        """Each fits, next to an error."""
        for cause in RunErrorCause:
            with self.subTest(cause=cause), self.admin() as cursor:
                cursor.execute(
                    "UPDATE api.runs SET status = 'failed', error_code = 'x',"
                    " finished_at = now(), error_cause = %s",
                    (cause.value,),
                )
                self.assertEqual(cursor.rowcount, 1)

    def test_runs(self) -> None:
        """Every status has its own columns."""
        self.assert_violates(
            "runs",
            {
                "chk_run_options": "options = '[]'",
                "chk_run_llm_settings": "llm_settings = '1'",
                "chk_run_attempts": "attempts = -1",
                "chk_run_lost_workers": "lost_workers = -1",
                "chk_run_heartbeat": "status = 'running'",
                "chk_run_finished": "status = 'canceled'",
                "chk_run_error": "error_code = 'x'",
                "chk_run_error_cause": "error_cause = 'rate_limited'",
                "chk_run_cache_hit": "cache_hit = TRUE",
                "chk_run_rendering": (
                    "status = 'failed', error_code = 'x', finished_at = now(),"
                    " rendering = TRUE, cache_hit = TRUE"
                ),
                "chk_run_render_pages": "render_pages = '{1}'",
            },
        )
        # Only translations have a result and can be rendered again.
        for change in ("rendering = TRUE, cache_hit = FALSE", "result_cache_key = 'a'"):
            self.assert_violates(
                "runs", {"chk_run_kind": f"kind = 'text_extraction', {change}"}
            )
        for pages in ("{}", "{0}", "{1501}", "{1,NULL}"):
            with self.subTest(pages=pages):
                with self.assertRaises(CheckViolation) as caught, self.admin() as cursor:
                    cursor.execute(
                        "UPDATE api.runs SET rendering = TRUE, cache_hit = FALSE,"
                        " render_pages = %s::integer[]",
                        (pages,),
                    )
                self.assertEqual(
                    caught.exception.diag.constraint_name, "chk_run_render_pages"
                )

    def test_edits(self) -> None:
        """Edits hold some text, and edited results are PDFs."""
        self.assert_violates("run_edits", {"chk_run_edit_text": "translated_text = ' '"})
        self.assert_violates(
            "run_edits", {"chk_run_edit_text": "translated_text = repeat('a', 10001)"}
        )
        self.assert_violates("run_edits", {
            "chk_run_edit_page": "added_page = 1501, x = 1, y = 2, width = 3, height = 4",
            "chk_run_edit_bbox": "added_page = 1",
            "chk_run_edit_background_color": "background_color = 'white'",
            "chk_run_edit_background_opacity": "background_opacity = 1.5",
            "chk_run_edit_text_opacity": "text_opacity = -0.5",
        })
        for geometry in ("x = 1", "x = -1, y = 2, width = 3, height = 4"):
            self.assert_violates("run_edits", {"chk_run_edit_bbox": geometry})
        for size in (0.99, 513):
            self.assert_violates(
                "run_edits", {"chk_run_edit_font_size": f"font_size = {size}"}
            )
        self.assert_violates(
            "edited_results", {"chk_edited_result_header": "content = 'text'"}
        )
        with self.admin() as cursor:
            cursor.execute("SELECT size_bytes FROM api.edited_results")
            self.assertEqual(cursor.fetchone(), (len(b"%PDF-edited"),))

    def test_extracted_pages(self) -> None:
        """Pages that a file can have, with as much text as the code keeps."""
        for page in (0, 1501):
            self.assert_violates(
                "extracted_pages", {"chk_extracted_page": f"page = {page}"}
            )
        text = "text = repeat('é', {})"
        self.assert_violates(
            "extracted_pages",
            {"chk_extracted_text": text.format(MAX_PAGE_TEXT_LENGTH + 1)},
        )
        with self.admin() as cursor:
            query = SQL("UPDATE api.extracted_pages SET {} RETURNING size_bytes")
            cursor.execute(query.format(SQL(text.format(MAX_PAGE_TEXT_LENGTH))))
            self.assertEqual(cursor.fetchone(), (2 * MAX_PAGE_TEXT_LENGTH,))

    def test_events(self) -> None:
        """Steps and pages only where they belong."""
        self.assert_violates(
            "run_events",
            {
                "chk_run_event_sequence": "sequence = 0",
                "chk_run_event_step": "step = 'ocr'",
                "chk_run_event_page": "page = 1",
                "chk_run_event_counts": "completed_pages = 1, cached_pages = 2",
            },
        )

    def test_ownership(self) -> None:
        """A setting can't use someone else's credential."""
        other = self.new_credential(self.new_user("second").id)

        with self.assertRaises(ForeignKeyViolation), self.admin() as cursor:
            cursor.execute(
                "UPDATE api.llm_settings SET credential_id = %s", (other.id,)
            )

    def test_folder_ownership(self) -> None:
        """A file can't be in someone else's folder."""
        other = self.new_user("second")

        with self.assertRaises(ForeignKeyViolation), self.admin() as cursor:
            cursor.execute(
                "INSERT INTO api.folders (user_id, name) VALUES (%s, 'x') RETURNING id",
                (other.id,),
            )
            cursor.execute("UPDATE api.files SET folder_id = %s", cursor.fetchone())

    def test_unique(self) -> None:
        """One name per user, and one file per content."""
        for query in (
            (
                "INSERT INTO api.users (id, username, email, password_hash)"
                " SELECT %(id)s, upper(username), 'x@y.zz', 'x' FROM api.users"
            ),
            (
                "INSERT INTO api.files (id, owner_id, name, content_sha256)"
                " SELECT %(id)s, owner_id, name, content_sha256 FROM api.files"
            ),
            (
                "INSERT INTO api.folders (id, user_id, name)"
                " SELECT %(id)s, user_id, upper(name::text) FROM api.folders"
            ),
        ):
            with (
                self.subTest(query=query),
                self.assertRaises(UniqueViolation),
                self.admin() as cursor,
            ):
                    cursor.execute(query, {"id": uuid7()})

    def test_cascades(self) -> None:
        """An account takes everything that is private with it."""
        with self.admin() as cursor:
            cursor.execute("DELETE FROM api.users")

        for table in _COLUMNS:
            if table in {"users", "file_contents", "login_failures", "password_reset_limits"}:
                continue
            with self.subTest(table=table):
                self.assertEqual(self.count(table), 0)
