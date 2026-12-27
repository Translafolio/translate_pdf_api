"""Bodies about text extractions and the text they read."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StrictBool

from .....domain.run import (
    DocumentType,
    OcrEngine,
    OcrQuality,
    RunError,
    RunErrorCause,
    RunStatus,
)
from .....domain.text_extraction import (
    MAX_PAGE_TEXT_LENGTH,
    ExtractedPage,
    TextExtraction,
    TextExtractionOptions,
)
from .base import LanguageCode, Schema
from .run import Pages, ProviderDiagnosticBody


class TextExtractionOptionsBody(Schema):
    """What to read and how."""

    language: LanguageCode
    document_type: DocumentType = DocumentType.DOCUMENT
    ocr_engine: OcrEngine = OcrEngine.RAPIDOCR
    ocr_quality: OcrQuality = OcrQuality.MEDIUM
    pages: Pages | None = None
    no_cache: StrictBool = False

    def to_domain(self) -> TextExtractionOptions:
        """Build the options."""
        return TextExtractionOptions(
            language=self.language,
            document_type=self.document_type,
            ocr_engine=self.ocr_engine,
            ocr_quality=self.ocr_quality,
            pages=None if self.pages is None else tuple(sorted(self.pages)),
            no_cache=self.no_cache,
        )

    @classmethod
    def from_domain(cls, options: TextExtractionOptions) -> Self:
        """Describe the options."""
        return cls(
            language=options.language,
            document_type=options.document_type,
            ocr_engine=options.ocr_engine,
            ocr_quality=options.ocr_quality,
            pages=None if options.pages is None else list(options.pages),
            no_cache=options.no_cache,
        )


class TextExtractionBody(Schema):
    """A text extraction and its progress."""

    id: UUID
    file_id: UUID
    status: RunStatus
    options: TextExtractionOptionsBody
    model: str | None
    completed_pages: int
    cached_pages: int
    total_pages: int | None
    error: RunError | None
    error_cause: RunErrorCause | None
    provider_diagnostic: ProviderDiagnosticBody | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def from_domain(cls, extraction: TextExtraction) -> Self:
        """Describe an extraction."""
        model, reading = extraction.ocr_model, extraction.reading
        return cls(
            id=extraction.id,
            file_id=extraction.file_id,
            status=extraction.status,
            options=TextExtractionOptionsBody.from_domain(extraction.options),
            model=None if model is None else model.model,
            completed_pages=reading.completed_pages,
            cached_pages=reading.cached_pages,
            total_pages=reading.total_pages,
            error=extraction.error,
            error_cause=extraction.error_cause,
            provider_diagnostic=(
                ProviderDiagnosticBody(**extraction.provider_diagnostic)
                if extraction.provider_diagnostic else None
            ),
            created_at=extraction.created_at,
            started_at=extraction.started_at,
            finished_at=extraction.finished_at,
        )


class TextExtractionPageBody(Schema):
    """One page of text extractions."""

    items: list[TextExtractionBody]
    next_cursor: UUID | None


class ExtractedPageBody(Schema):
    """The text of one page of the PDF."""

    page: int
    text: Annotated[str, Field(max_length=MAX_PAGE_TEXT_LENGTH)]

    @classmethod
    def from_domain(cls, page: ExtractedPage) -> Self:
        """Describe a page."""
        return cls(page=page.page, text=page.text)
