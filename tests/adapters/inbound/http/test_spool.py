"""Space for PDFs on disk."""

import unittest
from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.spool import Spool
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode


class SpoolTest(unittest.TestCase):
    """Two files in total, one for each user."""

    def setUp(self) -> None:
        """Start empty."""
        self.spool = Spool(2, 1)

    def assert_busy(self, user: int) -> None:
        """Check that a user can't reserve now."""
        with self.assertRaises(ApplicationError) as caught, self.spool.reserve(
            self.users[user]
        ):
            self.fail("Reserved too much")
        self.assertEqual(caught.exception.code, ProblemCode.UNAVAILABLE)
        self.assertEqual(caught.exception.retry_after_seconds, 10)

    def test_limits(self) -> None:
        """Both limits, and space comes back."""
        self.users = [uuid7(), uuid7(), uuid7()]
        with self.spool.reserve(self.users[0]):
            self.assert_busy(0)
            with self.spool.reserve(self.users[1]):
                self.assert_busy(2)
            with self.spool.reserve(self.users[2]):
                pass
        with self.spool.reserve(self.users[0]):
            pass

    def test_one_of_two_freed(self) -> None:
        """The user's other transfer still counts."""
        spool, user = Spool(5, 2), uuid7()
        with spool.reserve(user):
            with spool.reserve(user):
                pass
            with (
                spool.reserve(user),
                self.assertRaises(ApplicationError),
                spool.reserve(user),
            ):
                self.fail("Reserved too much")

    def test_freed_after_an_error(self) -> None:
        """A failed transfer gives its space back."""
        user = uuid7()
        with self.assertRaises(KeyError), self.spool.reserve(user):
            raise KeyError
        with self.spool.reserve(user):
            pass
