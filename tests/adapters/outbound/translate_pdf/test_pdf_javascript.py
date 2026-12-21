"""Finding JavaScript in PDFs."""

import tempfile
import unittest
from pathlib import Path

from translate_pdf_api.adapters.outbound.translate_pdf.pdf_javascript import (
    has_javascript,
)

from ....support.pdfs import new_document, write_pdf


class JavaScriptTest(unittest.TestCase):
    """Actions and scripts in any object."""

    def setUp(self) -> None:
        """A directory for the PDFs."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "file.pdf"

    def test_plain(self) -> None:
        """Nothing to find."""
        self.assertFalse(has_javascript(write_pdf(self.path, pages=2)))

    def test_action(self) -> None:
        """An action that runs when the PDF is opened."""
        self.assertTrue(has_javascript(write_pdf(self.path, script="app.alert(1)")))

    def test_objects(self) -> None:
        """Also a script alone, or an escaped name."""
        for value in ("<</JS (x)>>", "<</JS<78>>>", "<</S/Java#53cript>>"):
            with self.subTest(value=value):
                with new_document() as document:
                    document.new_page()
                    xref = document.get_new_xref()
                    document.update_object(xref, value)
                    document.xref_set_key(
                        document.pdf_catalog(), "Extra", f"{xref} 0 R"
                    )
                    document.save(self.path)
                self.assertTrue(has_javascript(self.path))

    def test_words(self) -> None:
        """The name alone is not a script."""
        with new_document() as document:
            document.new_page().insert_text((72, 72), "JavaScript /JS")
            document.set_metadata({"title": "About JavaScript"})
            document.save(self.path)

        self.assertFalse(has_javascript(self.path))
