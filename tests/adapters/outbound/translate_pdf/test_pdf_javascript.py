"""Finding JavaScript in PDFs."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translate_pdf.shared.pdf.model.pdf_validation_error import PdfValidationError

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

    def test_missing_bookmark_structure(self) -> None:
        """Only tolerate a missing object referenced solely by outline SE."""
        missing = RuntimeError("code=7: cannot find object in xref (2 0 R)")
        with patch("pymupdf.open") as opened:
            document = opened.return_value
            document.xref_length.return_value = 4
            document.get_outline_xrefs.return_value = [1, 3]
            document.xref_get_key.side_effect = lambda n, key: (
                ("xref", "2 0 R") if n == 1 else ("null", "null")
            )
            document.pdf_trailer.return_value = "<</Root 3 0 R>>"
            for other in ("<<>>", "<</OpenAction 2 0 R>>"):
                with self.subTest(other=other):
                    bookmark = "<</SE 2 0 R>>"
                    document.xref_object.side_effect = [
                        bookmark, missing, other, bookmark, other
                    ]
                    if other == "<<>>":
                        self.assertFalse(has_javascript(self.path))
                    else:
                        with self.assertRaises(PdfValidationError):
                            has_javascript(self.path)

            document.xref_object.side_effect = ["<<>>", missing, "<</JS(x)>>"]
            self.assertTrue(has_javascript(self.path))
            document.xref_object.side_effect = RuntimeError("unreadable object")
            with self.assertRaises(RuntimeError):
                has_javascript(self.path)
