"""The ports, which every adapter has to follow."""

from collections.abc import Mapping
from uuid import UUID

from translate_pdf_api.application import ports
from translate_pdf_api.domain.llm import LlmProvider, LlmSettings, LlmStepSettings
from translate_pdf_api.domain.run import (
    RunError,
    RunErrorCause,
    RunEventType,
    RunOptions,
)
from translate_pdf_api.domain.text_extraction import (
    ExtractedPage,
    TextExtractionOptions,
)

from ..support.models import ModelTestCase, signatures_of

_METHODS = {
    "UserStore": [
        "create_user",
        "get_user",
        "find_login",
        "login_blocked_until",
        "record_login_attempt",
        "create_session",
        "find_session",
        "delete_session",
        "delete_sessions",
        "change_password",
        "delete_user",
    ],
    "PasswordHasher": ["hash", "verify"],
    "PasswordResetStore": ["issue", "consume"],
    "ResetMailSender": ["send"],
    "LlmStore": [
        "list_credentials",
        "get_credential",
        "create_credential",
        "replace_credential",
        "delete_credential",
        "load_credentials",
        "get_settings",
        "replace_settings",
    ],
    "KeyCipher": ["encrypt", "decrypt"],
    "ModelCatalog": ["models"],
    "EndpointPolicy": ["allows", "test_connection"],
    "FileStore": [
        "add_file",
        "get_file",
        "list_files",
        "storage_totals",
        "load_content",
        "stream_content",
        "delete_file",
        "get_thumbnail",
        "save_thumbnail",
    ],
    "FolderStore": [
        "list_folders",
        "create_folder",
        "rename_folder",
        "delete_folder",
        "move_file",
    ],
    "PdfInspector": ["count_pages", "draw_thumbnail"],
    "EventSource": ["has_finished", "list_events"],
    "PdfTools": ["run"],
    "RunStore": [
        "create_run",
        "get_run",
        "list_runs",
        "latest_runs",
        "translated_pages",
        "request_cancel",
        "get_result",
        "get_editable",
        "request_render",
    ],
    "TextExtractionStore": [
        "create_extraction",
        "get_extraction",
        "list_extractions",
        "request_cancel",
        "delete_extraction",
        "list_pages",
    ],
    "TokenUsageStore": ["recent_usage"],
    "EditStore": [
        "load_edits",
        "save_edit",
        "history",
        "delete_edit",
        "delete_unused",
    ],
    "BlockSource": ["load_blocks"],
    "ResultStore": ["load_pdf"],
    "ResultCleaner": ["delete_unused"],
    "EventFeed": ["follow"],
    "LanguageCatalog": ["languages"],
    "Messenger": ["events_saved", "cancel_requested"],
    "Outbox": ["pending", "mark_published"],
    "JobQueue": ["consume"],
    "ExecutionStore": [
        "claim",
        "heartbeat",
        "release",
        "add_event",
        "complete",
        "complete_extraction",
        "load_render_input",
        "complete_render",
        "fail",
        "cancel",
    ],
    "RecoveryStore": ["recover"],
    "Translator": ["translate", "render", "extract_text"],
    "Clock": ["__call__"],
}

# What a use case hands to an adapter, or gets back, beyond the domain.
_PARAMETERS = {
    ("FileStore", "add_file"): ["user_id", "name", "content", "page_count", "quota"],
    ("FileStore", "list_files"): ["user_id", "limit", "before", "file_filter"],
    ("FileStore", "stream_content"): ["user_id", "file_id", "part"],
    ("FileStore", "save_thumbnail"): ["user_id", "file_id", "image"],
    ("FolderStore", "create_folder"): ["user_id", "name", "max_folders"],
    ("FolderStore", "rename_folder"): ["user_id", "folder_id", "name"],
    ("FolderStore", "move_file"): ["user_id", "file_id", "folder_id"],
    ("LlmStore", "replace_credential"): ["user_id", "previous", "value", "key"],
    ("UserStore", "record_login_attempt"): ["username", "failed", "delay", "memory"],
    ("RunStore", "create_run"): [
        "user_id",
        "file_id",
        "options",
        "llm",
        "max_active",
    ],
    ("ExecutionStore", "add_event"): ["claim", "event", "usage"],
    ("ExecutionStore", "complete"): ["claim", "cache_key", "sdk_run_id", "cache_hit"],
    ("ExecutionStore", "complete_extraction"): [
        "claim",
        "pages",
        "sdk_run_id",
        "cache_hit",
    ],
    ("ExecutionStore", "fail"): ["claim", "error", "cause", "diagnostic"],
    ("RunStore", "request_render"): [
        "user_id",
        "run_id",
        "pages",
        "max_active",
        "quota",
    ],
    ("TextExtractionStore", "create_extraction"): [
        "user_id",
        "file_id",
        "options",
        "ocr_model",
        "max_active",
        "quota",
    ],
    ("EditStore", "save_edit"): [
        "user_id",
        "run_id",
        "block_id",
        "text",
        "layout",
        "machine",
        "added_page",
    ],
    ("Translator", "translate"): ["user_id", "content", "options", "models"],
    ("Translator", "render"): ["user_id", "content", "options", "models", "work"],
    ("Translator", "extract_text"): ["user_id", "content", "options", "ocr_model"],
}


class PortsTest(ModelTestCase):
    """A change here changes a contract between layers."""

    def test_ports_and_their_methods(self) -> None:
        """No port or method appears or goes away unnoticed."""
        found = {
            name: list(signatures_of(value))
            for name, value in vars(ports).items()
            if isinstance(value, type)
            and value.__module__ == ports.__name__
            and value.__dict__.get("_is_protocol", False)
        }

        self.assertEqual(found, _METHODS)

    def test_parameters(self) -> None:
        """The order and names of the longer calls."""
        for (port, method), names in _PARAMETERS.items():
            with self.subTest(port=port, method=method):
                signature = signatures_of(getattr(ports, port))[method]
                found = [
                    part.split(":")[0].strip()
                    for part in signature[1 : signature.index(") ->")].split(", ")
                    if ":" in part
                ]
                self.assertEqual(found, names)

    def test_user_scoped_methods(self) -> None:
        """Private data is only reachable together with its user."""
        for port in (
            ports.LlmStore,
            ports.FileStore,
            ports.FolderStore,
            ports.EventSource,
            ports.RunStore,
            ports.TextExtractionStore,
            ports.TokenUsageStore,
        ):
            for name, signature in signatures_of(port).items():
                with self.subTest(port=port.__name__, method=name):
                    self.assertTrue(signature.startswith("(self, user_id: "))
        edits = signatures_of(ports.EditStore)
        for name in ("load_edits", "save_edit", "history", "delete_edit"):
            with self.subTest(port="EditStore", method=name):
                self.assertTrue(edits[name].startswith("(self, user_id: "))

    def test_editable_run(self) -> None:
        """Pages outside the file or the run's choice cannot be edited."""
        every = ports.EditableRun(b"key", None, 3)
        chosen = ports.EditableRun(b"key", (2, 3), 3)

        self.assertEqual(
            [every.has_page(page) for page in (0, 1, 3, 4)],
            [False, True, True, False],
        )
        self.assertEqual(
            [chosen.has_page(page) for page in (1, 2, 3)], [False, True, True]
        )

    def test_models(self) -> None:
        """The values that cross the ports."""
        self.assert_dataclass(
            ports.FinishedResult,
            {
                "file_name": str,
                "target_language": str,
                "cache_key": bytes | None,
                "edited": bytes | None,
            },
        )
        self.assert_dataclass(
            ports.EditableRun,
            {"cache_key": bytes, "pages": tuple[int, ...] | None, "page_count": int},
        )
        self.assert_dataclass(
            ports.RenderJob,
            {"cache_key": bytes | None, "pages": tuple[int, ...] | None},
        )
        self.assert_dataclass(
            ports.RenderInput,
            {
                "run_id": UUID,
                "cache_key": bytes,
                "pages": tuple[int, ...] | None,
                "edits": Mapping[UUID, ports.BlockEdit],
                "base_pdf": bytes | None,
            },
        )
        self.assert_dataclass(ports.RenderFinished, {"content": bytes})
        self.assert_dataclass(
            ports.UnsentEvent,
            {"run_id": UUID, "sequence": int, "type": RunEventType},
        )
        self.assert_dataclass(
            ports.RunClaim,
            {"run_id": UUID, "attempt": int, "user_id": UUID, "file_id": UUID},
        )
        self.assert_dataclass(
            ports.ExtractionClaim,
            {
                "run_id": UUID,
                "attempt": int,
                "user_id": UUID,
                "file_id": UUID,
                "options": TextExtractionOptions,
                "ocr_model": LlmStepSettings | None,
            },
        )
        self.assert_dataclass(
            ports.ExtractionFinished,
            {
                "pages": tuple[ExtractedPage, ...],
                "sdk_run_id": int,
                "cache_hit": bool,
            },
        )
        self.assert_dataclass(
            ports.Claim,
            {
                "run_id": UUID,
                "attempt": int,
                "user_id": UUID,
                "file_id": UUID,
                "options": RunOptions,
                "llm": LlmSettings,
                "render": ports.RenderJob | None,
            },
            {"render": None},
        )
        self.assert_dataclass(ports.Recovered, {"runs": int, "jobs": int})
        self.assert_dataclass(
            ports.ModelAccess,
            {
                "provider_model": str,
                "base_url": str | None,
                "verify_tls": bool,
                "api_key": str | None,
                "context_window_tokens": int | None,
                "max_output_tokens": int | None,
                "provider": LlmProvider,
                "model": str,
            },
        )
        self.assert_dataclass(
            ports.TranslationFinished,
            {"cache_key": bytes, "sdk_run_id": int | None, "cache_hit": bool},
        )

    def test_model_access_hides_its_key(self) -> None:
        """Logs and tracebacks only name the model."""
        access = ports.ModelAccess(
            "openai/model",
            None,
            True,
            "secret",
            None,
            None,
            LlmProvider.OPENAI,
            "model",
        )

        self.assertEqual(repr(access), "ModelAccess('openai/model')")

    def test_errors(self) -> None:
        """The exceptions of the ports."""
        failure = ports.TranslationFailed(RunError.TIMED_OUT)

        self.assertEqual((failure.error, str(failure)), (RunError.TIMED_OUT, "timed_out"))
        self.assertIsNone(failure.cause)
        caused = ports.TranslationFailed(
            RunError.OCR_FAILED, RunErrorCause.PROVIDER_AUTH_FAILED
        )
        self.assertEqual(
            (caused.error, caused.cause, str(caused)),
            (RunError.OCR_FAILED, RunErrorCause.PROVIDER_AUTH_FAILED, "ocr_failed"),
        )
        for error in (ports.KeyUnreadable, ports.RunLost, ports.TranslationFailed):
            with self.subTest(error=error.__name__):
                self.assertTrue(issubclass(error, Exception))

