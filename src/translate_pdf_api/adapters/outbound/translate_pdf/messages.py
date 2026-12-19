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


class JobJson(TypedDict):
    """The first line that a translation process reads. The PDF follows it."""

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


class EventJson(TypedDict):
    """Progress of a translation."""

    type: str
    step: str | None
    page: int | None
    completed_pages: int | None
    cached_pages: int | None
    total_pages: int | None
    error: str | None


class ResultJson(TypedDict):
    """Where the translated PDF was stored."""

    cache_key: str
    sdk_run_id: int | None
    cache_hit: bool


class FailureJson(TypedDict):
    """Why a translation stopped. The kind is a class name, for the log only."""

    error: str
    kind: str


class LogJson(TypedDict):
    """One line of the SDK's log."""

    logger: str
    level: int
    message: str


class UpdateJson(TypedDict, total=False):
    """One line that a translation process writes. Only one field is set."""

    event: EventJson
    result: ResultJson
    failure: FailureJson
    log: LogJson


class InspectionJson(TypedDict):
    """What a validation process found: the page count, or what is wrong."""

    page_count: int | None
    problem: str | None
