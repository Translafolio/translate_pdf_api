"""The SDK's log lines."""

import logging
import unittest
from unittest.mock import patch

from translate_pdf_api.adapters.outbound.translate_pdf.log_forwarder import (
    LogForwarder,
)
from translate_pdf_api.adapters.outbound.translate_pdf.messages import UpdateJson


class LogForwarderTest(unittest.TestCase):
    """A handler on the SDK's logger."""

    def setUp(self) -> None:
        """Install it, and put the logger back afterwards."""
        logger = logging.getLogger("translate_pdf")
        state = logger.level, logger.propagate, list(logger.handlers)

        def restore() -> None:
            logger.level, logger.propagate, logger.handlers = state

        self.addCleanup(restore)
        self.lines: list[UpdateJson] = []
        self.handler = LogForwarder(self.lines.append)
        self.handler.install()

    def test_forwards_the_sdk_only(self) -> None:
        """Info and above, not passed on to other handlers."""
        logger = logging.getLogger("translate_pdf.part")

        logger.debug("hidden")
        logger.info("page %s", 1)
        logging.getLogger("other").warning("not ours")

        self.assertEqual(
            self.lines,
            [
                {
                    "log": {
                        "logger": "translate_pdf.part",
                        "level": logging.INFO,
                        "message": "page 1",
                    }
                }
            ],
        )
        self.assertFalse(logging.getLogger("translate_pdf").propagate)

    def test_errors_without_their_messages(self) -> None:
        """Only the kind and place of an exception."""
        try:
            raise ValueError("secret")
        except ValueError:
            logging.getLogger("translate_pdf").exception("failed")

        message = self.lines[0].get("log", {"message": ""})["message"]
        self.assertIn("ValueError", message)
        self.assertNotIn("secret", message.replace('raise ValueError("secret")', ""))

    def test_long_lines_are_cut(self) -> None:
        """To what the worker reads in one line."""
        logging.getLogger("translate_pdf").info("a" * 5000)

        log = self.lines[0].get("log")
        if log is None:
            self.fail("No line")
        self.assertEqual(len(log["message"]), 4000)

    def test_broken_pipe(self) -> None:
        """A lost line doesn't stop the translation."""

        def write(_: UpdateJson) -> None:
            raise BrokenPipeError

        handler = LogForwarder(write)
        failed: list[logging.LogRecord] = []
        record = logging.makeLogRecord({"msg": "a"})

        with patch.object(handler, "handleError", failed.append):
            handler.emit(record)

        self.assertEqual(failed, [record])
