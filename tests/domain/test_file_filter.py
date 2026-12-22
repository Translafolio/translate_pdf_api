"""Which files are listed."""

from uuid import UUID

from translate_pdf_api.domain.file_filter import FileFilter, FileRunState
from translate_pdf_api.domain.run import RunStatus

from ..support.models import ModelTestCase


class FileFilterTest(ModelTestCase):
    """Conditions on the name and the latest run."""

    def test_model(self) -> None:
        """Without conditions, every file matches."""
        self.assert_dataclass(
            FileFilter,
            {
                "name_contains": str | None,
                "states": frozenset[FileRunState],
                "folder_id": UUID | None,
                "unsorted": bool,
            },
            {"name_contains": None, "folder_id": None, "unsorted": False},
        )
        self.assertEqual(FileFilter().states, frozenset())
        self.assertIsNone(FileFilter().name_pattern())

    def test_states(self) -> None:
        """Every status of a run, and one for files without runs."""
        self.assertEqual(
            [state.value for state in FileRunState],
            ["none", *(status.value for status in RunStatus)],
        )

    def test_name_pattern(self) -> None:
        """The text may be anywhere, and its wildcards are ordinary characters."""
        cases = {
            "vol": "%vol%",
            " ": "% %",
            "漫画": "%漫画%",
            "100%": "%100\\%%",
            "a_b": "%a\\_b%",
            "a\\b": "%a\\\\b%",
            "\\%_": "%\\\\\\%\\_%",
        }
        for text, pattern in cases.items():
            with self.subTest(text=text):
                self.assertEqual(FileFilter(text).name_pattern(), pattern)

    def test_empty_text(self) -> None:
        """It is no condition."""
        self.assertIsNone(FileFilter("").name_pattern())
