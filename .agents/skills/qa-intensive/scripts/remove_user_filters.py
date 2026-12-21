"""Check that every per-user SQL filter is held by a test.

Coverage can't tell: a query runs the same with and without its filter. In a copy of the
project, each ``owner_id = ?`` or ``user_id = ?`` of the adapters is removed in turn, and
the adapter tests must then fail. Needs the test servers:

    uv run --env-file tests/test.env python .agents/skills/qa-intensive/scripts/\\
        remove_user_filters.py
"""

import multiprocessing
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[4]
_ADAPTERS = "src/translate_pdf_api/adapters/outbound"
_FILTER = re.compile(r"\b((?:\w+\.)?(?:owner_id|user_id)) = (%s|%\(\w+\)s)")
_SKIPPED = (".git", ".venv", ".env", ".*_cache", "__pycache__")


def _run_tests(copy: Path) -> None:
    """Run the adapter tests of the copy, quietly, in a process of their own."""
    silence = os.open(os.devnull, os.O_WRONLY)
    os.dup2(silence, 1)
    os.dup2(silence, 2)
    os.chdir(copy)
    # Before the installed package, which points at the real project.
    sys.path[:0] = [str(copy / "src"), str(copy)]
    options = ["-q", "-x", "-p", "no:cacheprovider", "tests/adapters/outbound"]
    sys.exit(pytest.main(options))


def _tests_pass(copy: Path) -> bool:
    process = multiprocessing.get_context("spawn").Process(
        target=_run_tests, args=(copy,)
    )
    process.start()
    process.join(300)
    if process.is_alive():
        process.kill()
        process.join()
    return process.exitcode == 0


def main() -> None:
    """List the filters that no test holds."""
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "project"
        shutil.copytree(_REPO, copy, ignore=shutil.ignore_patterns(*_SKIPPED))
        if not _tests_pass(copy):
            sys.exit("The tests fail before anything is changed")
        total = unheld = 0
        for path in sorted((copy / _ADAPTERS).rglob("*.py")):
            original = path.read_text("utf-8")
            for match in _FILTER.finditer(original):
                total += 1
                before, after = original[: match.start()], original[match.end() :]
                path.write_text(f"{before}{match[2]}::uuid IS NOT NULL{after}", "utf-8")
                if _tests_pass(copy):
                    unheld += 1
                    line = before.count("\n") + 1
                    print(f"UNHELD {path.relative_to(copy)}:{line}  {match[0]}")
            path.write_text(original, "utf-8")
    print(f"{total - unheld} of {total} user filters are held by a test")


if __name__ == "__main__":
    main()
