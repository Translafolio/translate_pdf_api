"""The SDK's log, sent to the worker."""

import logging
from collections.abc import Callable

from ....logs import PrivateFormatter
from .messages import UpdateJson

_SDK_LOGGER = "translate_pdf"
# The worker reads at most 64 KiB per line, and JSON may escape every character.
_MAX_LENGTH = 4_000


class LogForwarder(logging.Handler):
    """Pass on the SDK's log lines, which never quote documents or providers.

    Other libraries make no such promise, so their logs stay out.
    """

    def __init__(self, write: Callable[[UpdateJson], None]) -> None:
        super().__init__(logging.INFO)
        self.setFormatter(PrivateFormatter("%(message)s"))
        self._write = write

    def install(self) -> None:
        """Listen to the SDK's loggers only."""
        logger = logging.getLogger(_SDK_LOGGER)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(self)

    def emit(self, record: logging.LogRecord) -> None:
        """Send one line. A lost one must not stop the translation."""
        try:
            self._write(
                {
                    "log": {
                        "logger": record.name,
                        "level": record.levelno,
                        "message": self.format(record)[:_MAX_LENGTH],
                    }
                }
            )
        except (OSError, TypeError, ValueError):
            self.handleError(record)
