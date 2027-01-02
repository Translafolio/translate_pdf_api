"""What the use cases need from the outside."""

import asyncio
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Mapping,
    Sequence,
)
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO, Protocol
from uuid import UUID

from ..domain.file import (
    ByteRange,
    StorageQuota,
    StorageTotals,
    StoredFile,
    StreamedDownload,
)
from ..domain.file_filter import FileFilter
from ..domain.folder import Folder
from ..domain.language import Language
from ..domain.llm import (
    CredentialInput,
    EncryptedKey,
    KnownModel,
    LlmCredential,
    LlmProvider,
    LlmSettings,
    LlmStep,
    LlmStepSettings,
    StoredCredential,
)
from ..domain.run import (
    EventDetails,
    ProviderDiagnostic,
    Run,
    RunError,
    RunErrorCause,
    RunEvent,
    RunEventType,
    RunOptions,
)
from ..domain.text_block import (
    BlockEdit,
    BlockLayoutPatch,
    EditHistoryEntry,
    MachineBlock,
)
from ..domain.text_extraction import (
    ExtractedPage,
    TextExtraction,
    TextExtractionOptions,
)
from ..domain.token_usage import TokenUsage
from ..domain.tools import PdfTool
from ..domain.user import LoginRecord, Session, User


class UserStore(Protocol):
    """Accounts and sessions."""

    def create_user(self, username: str, email: str, password_hash: str) -> User:
        """Create an account, or raise when the name or email is taken."""
        ...

    def get_user(self, user_id: UUID) -> User: ...

    def find_login(self, username: str) -> LoginRecord | None: ...

    def login_blocked_until(self, username: str) -> datetime | None:
        """Return until when sign-in is blocked for this name, if it is now."""
        ...

    def record_login_attempt(
        self,
        username: str,
        *,
        failed: bool,
        delay: Callable[[int], timedelta],
        memory: timedelta,
    ) -> datetime | None:
        """Settle a checked password, as one step that others can't slip into.

        When sign-in is blocked by now, return until when, and count nothing. Else count
        a failure and block for the delay it earns. Failures older than ``memory`` are
        forgotten.
        """
        ...

    def create_session(self, session: Session, password_hash: str) -> bool:
        """Save a session and clear the account's failed sign-ins.

        Return False, and save nothing, when this is no longer the account's password.
        """
        ...

    def find_session(self, token_sha256: bytes) -> Session | None:
        """Return a session that has not expired."""
        ...

    def delete_session(self, token_sha256: bytes) -> None: ...

    def delete_sessions(self, user_id: UUID) -> None:
        """Delete all sessions of an account."""
        ...

    def change_password(self, session: Session, old_hash: str, new_hash: str) -> bool:
        """Replace a password, and delete every session of its account but this one.

        Return False, and change nothing, when the old one is no longer current.
        """
        ...

    def delete_user(self, user_id: UUID) -> None:
        """Delete an account and all it owns, or raise while a run is active."""
        ...


class PasswordHasher(Protocol):
    """Slow hashing of passwords."""

    def hash(self, password: str) -> str: ...

    def verify(self, password: str, password_hash: str | None) -> bool:
        """Check a password, taking as long when there is no account."""
        ...


class PasswordResetStore(Protocol):
    """Issue and consume time-limited password reset tokens."""

    def issue(
        self, email: str, client_address: str, token_sha256: bytes, expires_at: datetime
    ) -> str | None:
        """Return the account email when the request is eligible, else None."""
        ...

    def consume(self, token_sha256: bytes, password_hash: str) -> bool:
        """Atomically replace the password and revoke sessions once."""
        ...


class ResetMailSender(Protocol):
    """Deliver a reset link through a private channel."""

    def send(self, email: str, url: str) -> None: ...


class LlmStore(Protocol):
    """Credentials and model settings."""

    def list_credentials(self, user_id: UUID) -> list[LlmCredential]: ...

    def get_credential(self, user_id: UUID, credential_id: UUID) -> LlmCredential: ...

    def create_credential(
        self,
        user_id: UUID,
        credential_id: UUID,
        value: CredentialInput,
        key: EncryptedKey | None,
    ) -> LlmCredential: ...

    def replace_credential(
        self,
        user_id: UUID,
        previous: LlmCredential,
        value: CredentialInput,
        key: EncryptedKey | None,
    ) -> LlmCredential | None:
        """Replace a credential. The stored key stays when no key is given.

        Return None when its endpoint is no longer that of ``previous``.
        """
        ...

    def delete_credential(self, user_id: UUID, credential_id: UUID) -> None: ...

    def load_credentials(
        self, user_id: UUID, credential_ids: Collection[UUID]
    ) -> dict[UUID, StoredCredential]:
        """Return those of the credentials that exist and belong to the user."""
        ...

    def get_settings(self, user_id: UUID) -> LlmSettings | None: ...

    def replace_settings(self, user_id: UUID, settings: LlmSettings) -> None: ...


class KeyUnreadable(Exception):
    """A stored key can't be opened with the server's encryption key."""


class KeyCipher(Protocol):
    """Encryption of API keys, bound to their user and credential."""

    def encrypt(
        self, api_key: str, user_id: UUID, credential_id: UUID
    ) -> EncryptedKey: ...

    def decrypt(self, key: EncryptedKey, user_id: UUID, credential_id: UUID) -> str:
        """Return the key, or raise KeyUnreadable."""
        ...


class ModelCatalog(Protocol):
    """The chat models known for each provider, for completing model names."""

    def models(self, provider: LlmProvider) -> Sequence[KnownModel]:
        """Return the provider's known models, by name."""
        ...


class EndpointPolicy(Protocol):
    """Which custom LLM endpoints the server may contact."""

    def allows(
        self,
        base_url: str,
        *,
        verify_tls: bool = True,
        provider: LlmProvider | None = None,
    ) -> bool:
        """Check a URL and the addresses it currently leads to."""
        ...

    def test_connection(self, value: CredentialInput) -> list[str] | None:
        """Return discovered model IDs, an empty list when none, or None on failure."""
        ...


class FileStore(Protocol):
    """Uploaded PDFs."""

    def add_file(
        self,
        user_id: UUID,
        name: str,
        content: Path,
        page_count: int,
        quota: StorageQuota,
    ) -> tuple[StoredFile, bool]:
        """Return the user's file with this content and whether it is new.

        Raises when a new file would exceed the quota.
        """
        ...

    def get_file(self, user_id: UUID, file_id: UUID) -> StoredFile: ...

    def list_files(
        self, user_id: UUID, limit: int, before: UUID | None, file_filter: FileFilter
    ) -> list[StoredFile]:
        """Return the user's files that match the filter, newest first."""
        ...

    def storage_totals(self, user_id: UUID) -> StorageTotals:
        """Count what the user's storage holds."""
        ...

    def load_content(self, user_id: UUID, file_id: UUID) -> bytes:
        """Return a whole PDF at once."""
        ...

    def stream_content(
        self, user_id: UUID, file_id: UUID, part: ByteRange | None = None
    ) -> StreamedDownload:
        """Return a PDF, or some of its bytes, read while it is sent."""
        ...

    def delete_file(self, user_id: UUID, file_id: UUID) -> None:
        """Delete a file and its runs, or raise while one is active."""
        ...

    def get_thumbnail(self, user_id: UUID, file_id: UUID) -> bytes | None:
        """Return the picture of the first page, or None before it is drawn.

        Raises when drawing it has failed before.
        """
        ...

    def save_thumbnail(
        self, user_id: UUID, file_id: UUID, image: bytes | None
    ) -> None:
        """Keep the picture of the first page, or with None that it can't be drawn."""
        ...


class FolderStore(Protocol):
    """Folders, and which files are in them."""

    def list_folders(self, user_id: UUID) -> list[Folder]:
        """Return the user's folders, by name."""
        ...

    def create_folder(self, user_id: UUID, name: str, max_folders: int) -> Folder:
        """Create a folder, or raise when its name is taken or there are too many."""
        ...

    def rename_folder(self, user_id: UUID, folder_id: UUID, name: str) -> Folder:
        """Rename a folder, or raise when another one has the name."""
        ...

    def delete_folder(self, user_id: UUID, folder_id: UUID) -> None:
        """Delete a folder. Its files stay, in no folder."""
        ...

    def move_file(self, user_id: UUID, file_id: UUID, folder_id: UUID | None) -> None:
        """Put a file into a folder, or raise when either does not exist."""
        ...


class PdfInspector(Protocol):
    """Safe parsing of untrusted PDFs."""

    async def count_pages(self, content: Path) -> int:
        """Return the page count, or raise when the PDF is unusable."""
        ...

    async def draw_thumbnail(self, content: Path) -> bytes | None:
        """Return a JPEG of the first page, or None when it can't be drawn."""
        ...


class PdfTools(Protocol):
    """Safe changes of untrusted PDFs and pictures."""

    async def run(
        self, tool: PdfTool, sources: Sequence[Path], result: IO[bytes]
    ) -> None:
        """Check the sources, use the tool on them and write the new file.

        Raises when a source is unusable or the new file is too large. Canceling
        stops the tool.
        """
        ...


@dataclass(frozen=True)
class FinishedResult:
    """Where a run's PDF is, and the name of the file it came from.

    ``edited`` is the PDF rendered with the run's edits, once there is one.
    """

    file_name: str
    target_language: str
    cache_key: bytes | None
    edited: bytes | None


@dataclass(frozen=True)
class EditableRun:
    """A run whose machine translation can be read and edited."""

    cache_key: bytes
    pages: tuple[int, ...] | None
    page_count: int

    def has_page(self, page: int) -> bool:
        """Tell whether the run translated a page of its file."""
        if self.pages is None:
            return 1 <= page <= self.page_count
        return page in self.pages


class EventSource(Protocol):
    """Runs of one kind, whose events can be followed."""

    def has_finished(self, user_id: UUID, run_id: UUID) -> bool:
        """Tell whether a run is over, or raise when the user has no such run."""
        ...

    def list_events(
        self, user_id: UUID, run_id: UUID, after: int, limit: int
    ) -> list[RunEvent]:
        """Return the events that follow a sequence number."""
        ...


class RunStore(EventSource, Protocol):
    """Translation runs and their events, as their owner sees them.

    Runs of another kind don't exist here.
    """

    def create_run(
        self,
        user_id: UUID,
        file_id: UUID,
        options: RunOptions,
        llm: LlmSettings,
        max_active: int,
    ) -> tuple[Run, bool]:
        """Return a run and whether it is new.

        An unfinished run that does the same is returned instead of a new one. Raises
        when the user has too many unfinished runs.
        """
        ...

    def get_run(self, user_id: UUID, run_id: UUID) -> Run: ...

    def list_runs(
        self, user_id: UUID, file_id: UUID | None, limit: int, before: UUID | None
    ) -> list[Run]: ...

    def latest_runs(self, user_id: UUID, file_ids: list[UUID]) -> dict[UUID, Run]:
        """Return the newest run of each of these files that has one, by file."""
        ...

    def translated_pages(self, user_id: UUID, file_ids: list[UUID]) -> dict[UUID, int]:
        """Count the pages of each file that are in the result of a completed run."""
        ...

    def request_cancel(self, user_id: UUID, run_id: UUID) -> Run:
        """Cancel a queued run, or ask for a running one to be stopped."""
        ...

    def get_result(self, user_id: UUID, run_id: UUID) -> FinishedResult:
        """Find the PDF of a completed run, or raise while it isn't one."""
        ...

    def get_editable(self, user_id: UUID, run_id: UUID) -> EditableRun:
        """Find a completed run's machine translation, or raise without one."""
        ...

    def request_render(
        self,
        user_id: UUID,
        run_id: UUID,
        pages: tuple[int, ...] | None,
        max_active: int,
        quota: StorageQuota,
    ) -> Run:
        """Queue the rendering of a completed run's pages, or raise when it can't be.

        Raises when the user has too many unfinished runs, or their storage is full.
        """
        ...


class TextExtractionStore(EventSource, Protocol):
    """Text extractions, their events and texts, as their owner sees them.

    Runs of another kind don't exist here.
    """

    def create_extraction(
        self,
        user_id: UUID,
        file_id: UUID,
        options: TextExtractionOptions,
        ocr_model: LlmStepSettings | None,
        max_active: int,
        quota: StorageQuota,
    ) -> tuple[TextExtraction, bool]:
        """Return an extraction and whether it is new.

        An unfinished one that does the same is returned instead of a new one. Raises
        when the user has too many unfinished runs of any kind, or no storage left.
        """
        ...

    def get_extraction(self, user_id: UUID, extraction_id: UUID) -> TextExtraction: ...

    def list_extractions(
        self, user_id: UUID, file_id: UUID | None, limit: int, before: UUID | None
    ) -> list[TextExtraction]: ...

    def request_cancel(self, user_id: UUID, extraction_id: UUID) -> TextExtraction:
        """Cancel a queued extraction, or ask for a running one to be stopped."""
        ...

    def delete_extraction(self, user_id: UUID, extraction_id: UUID) -> None:
        """Delete an extraction and its text, or raise while it is unfinished."""
        ...

    def list_pages(
        self, user_id: UUID, extraction_id: UUID, after: int, limit: int
    ) -> list[ExtractedPage]:
        """Return the pages that follow a page number, or raise before completion."""
        ...


class TokenUsageStore(Protocol):
    """What the runs of each user used, also those that were deleted."""

    def recent_usage(self, user_id: UUID, days: int) -> list[TokenUsage]:
        """Return the totals of the last days in UTC, most tokens first."""
        ...


class EditStore(Protocol):
    """The edits and boxes that users added to their runs."""

    def load_edits(self, user_id: UUID, run_id: UUID) -> dict[UUID, BlockEdit]:
        """Return the run's edits by block ID."""
        ...

    def save_edit(
        self,
        user_id: UUID,
        run_id: UUID,
        block_id: UUID,
        text: str,
        layout: BlockLayoutPatch,
        *,
        machine: MachineBlock | None = None,
        added_page: int | None = None,
    ) -> BlockEdit:
        """Apply an edit or create a box, returning its effective values."""
        ...

    def history(
        self, user_id: UUID, run_id: UUID, block_id: UUID
    ) -> list[EditHistoryEntry]:
        """Return the block's previous text values, newest first."""
        ...

    def delete_edit(
        self,
        user_id: UUID,
        run_id: UUID,
        block_id: UUID,
        *,
        machine_text: str | None = None,
    ) -> None:
        """Remove one edit, if there is one."""
        ...

    def delete_unused(self, unused_for: timedelta) -> int:
        """Delete the PDFs rendered with edits of every user, unused for this long.

        Return how many were deleted. The edits stay.
        """
        ...


class BlockSource(Protocol):
    """The text blocks that the SDK stored for a translated PDF."""

    def load_blocks(self, cache_key: bytes, page: int) -> list[MachineBlock] | None:
        """Return one page's blocks in reading order, or None when they are gone."""
        ...


class ResultStore(Protocol):
    """Translated PDFs in the SDK's shared cache."""

    def load_pdf(self, cache_key: bytes) -> bytes | None: ...


class ResultCleaner(Protocol):
    """Removal of what the SDK's cache keeps longer than needed."""

    def delete_unused(self, unused_for: timedelta) -> int:
        """Delete the results of every user that were unused for this long.

        Return how many documents were deleted.
        """
        ...


class EventFeed(Protocol):
    """News about runs, as it happens."""

    def follow(self, run_id: UUID) -> AbstractContextManager[asyncio.Event]:
        """Return a signal that is set whenever the run has new events."""
        ...


class LanguageCatalog(Protocol):
    """Languages of the SDK."""

    def languages(self) -> Sequence[Language]: ...


class Messenger(Protocol):
    """Prompt delivery of what was saved. Nothing is lost when it is down.

    Both methods return at once and may be called from any thread.
    """

    def events_saved(self) -> None:
        """Send the events that were just saved."""
        ...

    def cancel_requested(self, run_id: UUID) -> None:
        """Tell the workers to stop a run."""
        ...


@dataclass(frozen=True)
class UnsentEvent:
    """What a message says about an event. Clients get the rest from the API."""

    run_id: UUID
    sequence: int
    type: RunEventType


class Outbox(Protocol):
    """Saved events that still have to be sent."""

    def pending(self) -> list[UnsentEvent]:
        """Return the oldest unsent events, or an empty list when all were sent."""
        ...

    def mark_published(self, events: Sequence[UnsentEvent]) -> None:
        """Remember that events were sent."""
        ...


class JobQueue(Protocol):
    """Runs that wait for a worker, and requests to stop one."""

    async def consume(
        self,
        process: Callable[[UUID], Awaitable[bool]],
        cancel: Callable[[UUID], None],
    ) -> None:
        """Hand out jobs one at a time, for as long as the process lives.

        A job is confirmed once it was processed, or delivered again when that returns
        False. Every worker is told about every run that is to be canceled.
        """
        ...


@dataclass(frozen=True)
class RenderJob:
    """Pages of a completed run to render again with its edits.

    ``cache_key`` is None when the run's stored PDF is gone by now.
    """

    cache_key: bytes | None
    pages: tuple[int, ...] | None


@dataclass(frozen=True)
class RunClaim:
    """A worker's right to execute one attempt of a run of any kind."""

    run_id: UUID
    attempt: int
    user_id: UUID
    file_id: UUID


@dataclass(frozen=True)
class Claim(RunClaim):
    """The right to execute a translation, or to render its pages again."""

    options: RunOptions
    llm: LlmSettings
    render: RenderJob | None = None


@dataclass(frozen=True)
class ExtractionClaim(RunClaim):
    """The right to execute a text extraction. Only the LLM engine uses a model."""

    options: TextExtractionOptions
    ocr_model: LlmStepSettings | None


type AnyClaim = Claim | ExtractionClaim


@dataclass(frozen=True)
class Recovered:
    """How many runs were taken from lost workers, and how many jobs are sent again."""

    runs: int
    jobs: int


class RunLost(Exception):
    """Another worker took the run over, or its file was deleted."""


class ExecutionStore(Protocol):
    """Runs, as the worker that executes them sees them.

    Every write raises RunLost when the claim is no longer the current attempt.
    """

    def claim(self, run_id: UUID) -> AnyClaim | None:
        """Start an attempt of a queued run, or return None when it isn't queued."""
        ...

    def heartbeat(self, claim: RunClaim) -> bool:
        """Show that the worker is alive, and tell whether the user asked to cancel."""
        ...

    def release(self, claim: RunClaim) -> None:
        """Queue the run again, without counting its worker as lost."""
        ...

    def add_event(
        self, claim: RunClaim, event: EventDetails, usage: Sequence[TokenUsage] = ()
    ) -> bool:
        """Save an event and tell whether the user asked to cancel.

        ``usage`` is what the run's models used since the event before, and is added up
        in the same step.
        """
        ...

    def complete(
        self, claim: Claim, cache_key: bytes, sdk_run_id: int | None, *, cache_hit: bool
    ) -> None: ...

    def complete_extraction(
        self,
        claim: ExtractionClaim,
        pages: Sequence[ExtractedPage],
        sdk_run_id: int,
        *,
        cache_hit: bool,
    ) -> None:
        """Keep the text of the pages and end the extraction, all or nothing."""
        ...

    def load_render_input(
        self, claim: Claim
    ) -> tuple[dict[UUID, BlockEdit], bytes | None]:
        """Return the run's edits by block ID, and the PDF rendered with them before."""
        ...

    def complete_render(self, claim: Claim, content: bytes) -> None:
        """Keep the PDF rendered with the run's edits, and end the rendering."""
        ...

    def fail(
        self,
        claim: RunClaim,
        error: RunError,
        cause: RunErrorCause | None = None,
        diagnostic: ProviderDiagnostic | None = None,
    ) -> None:
        """End a run that can't be completed, or a rendering, which keeps the result."""
        ...

    def cancel(self, claim: RunClaim) -> None:
        """End a run that the user canceled, or a rendering, which keeps the result."""
        ...


class RecoveryStore(Protocol):
    """Runs that nobody works on, although they have not finished."""

    def recover(
        self, worker_lost_after: timedelta, resend_job_after: timedelta
    ) -> Recovered:
        """Queue or finish the runs of lost workers, and have lost jobs sent again."""
        ...


@dataclass(frozen=True)
class ModelAccess:
    """Everything needed to call one model. Only ever kept in memory."""

    provider_model: str
    base_url: str | None
    verify_tls: bool
    api_key: str | None
    context_window_tokens: int | None
    max_output_tokens: int | None
    # As the user chose them, for the token usage.
    provider: LlmProvider
    model: str

    def __repr__(self) -> str:
        """Keep the key out of logs and tracebacks."""
        return f"ModelAccess({self.provider_model!r})"


@dataclass(frozen=True)
class TranslationFinished:
    """The last thing a successful translation reports."""

    cache_key: bytes
    sdk_run_id: int | None
    cache_hit: bool


@dataclass(frozen=True)
class RenderInput:
    """What rendering a run's pages again needs, apart from its file and models."""

    run_id: UUID
    cache_key: bytes
    pages: tuple[int, ...] | None
    edits: Mapping[UUID, BlockEdit]
    base_pdf: bytes | None


@dataclass(frozen=True)
class RenderFinished:
    """The last thing a successful rendering reports: the whole PDF."""

    content: bytes


@dataclass(frozen=True)
class ExtractionFinished:
    """The last thing a successful text extraction reports."""

    pages: tuple[ExtractedPage, ...]
    sdk_run_id: int
    # Whether every page came from the cache.
    cache_hit: bool


class TranslationFailed(Exception):
    """The work of a run stopped with an error that is safe to show."""

    def __init__(
        self, error: RunError, cause: RunErrorCause | None = None,
        diagnostic: ProviderDiagnostic | None = None,
    ) -> None:
        super().__init__(error.value)
        self.error = error
        self.cause = cause
        self.diagnostic = diagnostic


class Translator(Protocol):
    """The SDK, in a process of its own."""

    def translate(
        self,
        user_id: UUID,
        content: bytes,
        options: RunOptions,
        models: dict[LlmStep, ModelAccess],
    ) -> AsyncGenerator[EventDetails | TranslationFinished]:
        """Report progress and then the result, or raise TranslationFailed.

        Only results of the same user's earlier runs are reused.
        Closing the iterator early stops the translation.
        """
        ...

    def render(
        self,
        user_id: UUID,
        content: bytes,
        options: RunOptions,
        models: dict[LlmStep, ModelAccess],
        work: RenderInput,
    ) -> AsyncGenerator[EventDetails | RenderFinished]:
        """Render pages again with edits, reporting the rendering step, or raise.

        The pages that were not chosen are copied from ``work.base_pdf``, or from the
        stored PDF without one. Nothing is stored in the SDK's cache. Edits of blocks
        that are read differently by now are left out. Closing the iterator early
        stops the rendering.
        """
        ...

    def extract_text(
        self,
        user_id: UUID,
        content: bytes,
        options: TextExtractionOptions,
        ocr_model: ModelAccess | None,
    ) -> AsyncGenerator[EventDetails | ExtractionFinished]:
        """Report the OCR step and then the text, or raise TranslationFailed.

        Only results of the same user's earlier runs are reused. Closing the iterator
        early stops the reading.
        """
        ...


class Clock(Protocol):
    """The current time."""

    def __call__(self) -> datetime: ...
