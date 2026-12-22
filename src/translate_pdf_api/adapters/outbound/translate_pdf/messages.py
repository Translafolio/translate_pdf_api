"""What the server and its SDK processes tell each other, as lines of JSON."""

from typing import TypedDict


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


# The rendering process leaves the PDF in its working directory, under this name.
RENDERED_FILE_NAME = "rendered.pdf"


# The extraction process leaves a list of PageJson there, under this name.
EXTRACTED_FILE_NAME = "extracted.json"


class RenderJson(TypedDict):
    """Pages of a completed run to render again with its edits.

    The PDF rendered before, if any, comes right after the job line, with the number of
    bytes of ``base_size``.
    """

    run_id: str
    cache_key: str
    pages: list[int] | None
    edits: dict[str, str]
    base_size: int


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
    series: str | None
    no_cache: bool
    render: RenderJson | None


class ExtractionJobJson(TypedDict):
    """The first line that an extraction process reads. The PDF follows it.

    ``ocr_model`` is only set for the engine that uses one.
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
    """The rendering is done, and its PDF is in RENDERED_FILE_NAME."""

    page_count: int


class PageJson(TypedDict):
    """The text of one page, by the page's number in the PDF."""

    page: int
    text: str


class ExtractedJson(TypedDict):
    """The text is read, and in EXTRACTED_FILE_NAME."""

    sdk_run_id: int
    cache_hit: bool


class FailureJson(TypedDict):
    """Why the work stopped. The kind is a class name, never a message."""

    error: str
    kind: str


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
