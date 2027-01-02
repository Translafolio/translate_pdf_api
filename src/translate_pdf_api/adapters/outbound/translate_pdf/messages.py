"""What the server and its SDK processes tell each other, as lines of JSON."""

from typing import NotRequired, TypedDict

from ....domain.run import ProviderDiagnostic
from ....domain.text_block import BlockEdit


class DatabaseJson(TypedDict):
    """Connection settings of the database that holds the SDK's cache."""

    host: str
    port: int
    database: str
    user: str
    password: str


class ModelJson(TypedDict):
    """One model, with its key."""

    model: str
    base_url: str | None
    verify_tls: bool
    api_key: str | None
    context_window_tokens: int | None
    max_output_tokens: int | None


class BlockEditJson(TypedDict):
    """The persisted text and overrides for one block or added box."""

    translated_text: str
    bbox: list[float] | None
    background_enabled: bool | None
    background_color: str | None
    background_opacity: float | None
    text_opacity: float | None
    added_page: int | None
    font_size: float | None
    show_original: bool | None


def block_edit_to_json(edit: BlockEdit) -> BlockEditJson:
    """Serialize an edit for the rendering process."""
    box = edit.bbox
    return {
        "translated_text": edit.translated_text,
        "bbox": None if box is None else [box.x, box.y, box.width, box.height],
        "background_enabled": edit.background_enabled,
        "background_color": edit.background_color,
        "background_opacity": edit.background_opacity,
        "text_opacity": edit.text_opacity,
        "added_page": edit.added_page,
        "font_size": edit.font_size,
        "show_original": edit.show_original,
    }


class RenderJson(TypedDict):
    """Pages of a completed run to render again with its edits.

    The PDF rendered before, if any, comes right after the job line, with the number of
    bytes of ``base_size``. ``result`` is the descriptor of an open file, which gets the
    new PDF. The server never opens a path that the process could have changed.
    """

    run_id: str
    cache_key: str
    pages: list[int] | None
    edits: dict[str, BlockEditJson]
    base_size: int
    result: int


class JobJson(TypedDict):
    """The first line that a translation process reads. The PDF follows it.

    With ``render`` set, the process renders a completed run's pages again instead.
    """

    database: DatabaseJson
    cache_scope: str
    allow_private_hosts: bool
    models: dict[str, ModelJson]
    source_language: str
    target_language: str
    document_type: str
    ocr_engine: str
    ocr_quality: str
    pages: list[int] | None
    no_cache: bool
    render: RenderJson | None


class ExtractionJobJson(TypedDict):
    """The first line that an extraction process reads. The PDF follows it.

    ``ocr_model`` is only set for the engine that uses one. ``result`` is the descriptor
    of an open file, which gets the text as a list of PageJson.
    """

    database: DatabaseJson
    cache_scope: str
    allow_private_hosts: bool
    ocr_model: ModelJson | None
    language: str
    document_type: str
    ocr_engine: str
    ocr_quality: str
    pages: list[int] | None
    no_cache: bool
    result: int


class TokensJson(TypedDict):
    """What the model of one step used so far in the process."""

    step: str
    prompt_tokens: int
    completion_tokens: int
    calls: int
    unreported_calls: int


class EventJson(TypedDict):
    """Progress of a translation or an extraction."""

    type: str
    step: str | None
    page: int | None
    completed_pages: int | None
    cached_pages: int | None
    total_pages: int | None
    error: str | None
    tokens: list[TokensJson]


class ResultJson(TypedDict):
    """Where the translated PDF was stored."""

    cache_key: str
    sdk_run_id: int | None
    cache_hit: bool


class RenderedJson(TypedDict):
    """The rendering is done, and its PDF is in the result file."""

    page_count: int


class PageJson(TypedDict):
    """The text of one page, by the page's number in the PDF."""

    page: int
    text: str


class ExtractedJson(TypedDict):
    """The text is read, and in the result file."""

    sdk_run_id: int
    cache_hit: bool


class FailureJson(TypedDict):
    """Why the work stopped. The kind is a class name, never a message."""

    error: str
    kind: str
    diagnostic: NotRequired[ProviderDiagnostic]


class LogJson(TypedDict):
    """One line of the SDK's log."""

    logger: str
    level: int
    message: str


class UpdateJson(TypedDict, total=False):
    """One line that an SDK process writes. Only one field is set."""

    event: EventJson
    result: ResultJson
    rendered: RenderedJson
    extracted: ExtractedJson
    failure: FailureJson
    log: LogJson


class InspectionJson(TypedDict):
    """What a validation process found: the page count, or what is wrong."""

    page_count: int | None
    problem: str | None
