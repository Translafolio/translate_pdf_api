"""Log setup."""

import logging
import traceback
from types import TracebackType

type _ExceptionInfo = (
    tuple[type[BaseException], BaseException, TracebackType | None]
    | tuple[None, None, None]
)


class PrivateFormatter(logging.Formatter):
    """Show where errors happened, without their messages.

    Messages of databases, PDF libraries and LLM providers can hold document text,
    emails and other values that don't belong in a log.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Describe a record, even if a filter already wrote its exception out.

        LiteLLM installs one that does, on the loggers of the web server as well.
        """
        record.exc_text = None
        return super().format(record)

    def formatException(self, ei: _ExceptionInfo) -> str:
        """Describe an exception and what caused it."""
        error = ei[1]
        parts: list[str] = []
        while error is not None:
            frames = "".join(traceback.format_tb(error.__traceback__))
            parts.append(f"{type(error).__qualname__}\n{frames}".rstrip())
            error = error.__cause__ or error.__context__
        return "\nCaused by: ".join(parts)


def configure_logging() -> None:
    """Send every log line to the console in one format."""
    handler = logging.StreamHandler()
    handler.setFormatter(
        PrivateFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    logging.basicConfig(level=logging.INFO, handlers=[handler])
