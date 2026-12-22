"""Conversion between text extractions and their rows."""

from typing import TypedDict

from ....domain.llm import LlmStep, LlmStepSettings
from ....domain.run import DocumentType, OcrEngine, OcrQuality
from ....domain.text_extraction import TextExtractionOptions
from .run_rows import StepSettingsJson, step_from_json, step_to_json


class ExtractionOptionsJson(TypedDict):
    """Options of a text extraction as stored in api.runs.options."""

    language: str
    document_type: str
    ocr_engine: str
    ocr_quality: str
    pages: list[int] | None
    no_cache: bool


def extraction_options_to_json(options: TextExtractionOptions) -> ExtractionOptionsJson:
    """Describe the options for storage."""
    return {
        "language": options.language,
        "document_type": options.document_type.value,
        "ocr_engine": options.ocr_engine.value,
        "ocr_quality": options.ocr_quality.value,
        "pages": None if options.pages is None else list(options.pages),
        "no_cache": options.no_cache,
    }


def extraction_options_from_json(value: ExtractionOptionsJson) -> TextExtractionOptions:
    """Rebuild stored options."""
    pages = value["pages"]
    return TextExtractionOptions(
        language=value["language"],
        document_type=DocumentType(value["document_type"]),
        ocr_engine=OcrEngine(value["ocr_engine"]),
        ocr_quality=OcrQuality(value["ocr_quality"]),
        pages=None if pages is None else tuple(pages),
        no_cache=value["no_cache"],
    )


def ocr_model_to_json(model: LlmStepSettings | None) -> dict[str, StepSettingsJson]:
    """Describe the model that reads the pages, or that none does."""
    return {} if model is None else {LlmStep.OCR.value: step_to_json(model)}


def ocr_model_from_json(value: dict[str, StepSettingsJson]) -> LlmStepSettings | None:
    """Rebuild the stored model that reads the pages, if there is one."""
    stored = value.get(LlmStep.OCR.value)
    return None if stored is None else step_from_json(stored)
