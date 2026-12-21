"""Logs without messages of errors."""

import logging
import sys
import unittest

from translate_pdf_api.logs import PrivateFormatter, configure_logging


def _chain() -> None:
    try:
        raise KeyError("first secret")
    except KeyError as error:
        raise ValueError("second secret") from error


class PrivateFormatterTest(unittest.TestCase):
    """Kinds and places, but no messages."""

    def _record(self) -> logging.LogRecord:
        try:
            _chain()
        except ValueError:
            return logging.LogRecord(
                "name", logging.ERROR, __file__, 1, "failed %s", ("x",), sys.exc_info()
            )
        self.fail("Nothing raised")

    def test_exceptions(self) -> None:
        """Each cause, without what it says."""
        record = self._record()
        record.exc_text = "a filter wrote the secret"

        text = PrivateFormatter("%(message)s").format(record)

        self.assertTrue(text.startswith("failed x\nValueError\n"))
        self.assertIn("\nCaused by: KeyError\n", text)
        self.assertIn("in _chain", text)
        self.assertNotIn("a filter wrote", text)
        self.assertNotIn("second secret\n", text)

    def test_context(self) -> None:
        """Also errors raised while handling another."""
        try:
            try:
                raise KeyError
            except KeyError:
                # Fails while the first error is handled, so that one is its context.
                int("not a number")
        except ValueError:
            info = sys.exc_info()

        text = PrivateFormatter().formatException(info)

        self.assertIn("Caused by: KeyError", text)


class ConfigureLoggingTest(unittest.TestCase):
    """One handler on the console."""

    def test_handler(self) -> None:
        """At info, with the private format."""
        root = logging.getLogger()
        level, handlers = root.level, list(root.handlers)

        def restore() -> None:
            root.level, root.handlers = level, handlers

        self.addCleanup(restore)
        root.handlers = []

        configure_logging()

        self.assertEqual(root.level, logging.INFO)
        [handler] = root.handlers
        self.assertIsInstance(handler.formatter, PrivateFormatter)
