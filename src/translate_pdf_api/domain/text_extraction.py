"""Text extractions: runs that only read the pages of a file."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from .llm import LlmStepSettings
from .run import (
    DocumentType,
    OcrEngine,
    OcrQuality,
    ProviderDiagnostic,
    RunError,
    RunErrorCause,
    RunStatus,
    RunStep,
)

# Characters kept of one page. Far more than fits on a readable one.
MAX_PAGE_TEXT_LENGTH = 100_000


@dataclass(frozen=True)
class TextExtractionOptions:
    """What to read and how, apart from the model."""

    language: str
    document_type: DocumentType = DocumentType.DOCUMENT
    ocr_engine: OcrEngine = OcrEngine.RAPIDOCR
    ocr_quality: OcrQuality = OcrQuality.MEDIUM
    pages: tuple[int, ...] | None = None
    no_cache: bool = False


@dataclass(frozen=True)
class TextExtraction:
    """A text extraction and its progress."""

    id: UUID
    file_id: UUID
    status: RunStatus
    options: TextExtractionOptions
    # Only the LLM engine uses a model.
    ocr_model: LlmStepSettings | None
    reading: RunStep
    error: RunError | None
    error_cause: RunErrorCause | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    provider_diagnostic: ProviderDiagnostic | None = None


@dataclass(frozen=True)
class ExtractedPage:
    """The text of one page, by the page's number in the file."""

    page: int
    text: str
