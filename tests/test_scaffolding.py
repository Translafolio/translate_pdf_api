"""Every module has a test of its own, which mirrors its path."""

import ast
import unittest
from pathlib import Path

_TESTS = Path(__file__).parent
_ROOT = _TESTS.parent
_SOURCE = _ROOT / "src" / "translate_pdf_api"
_WORKFLOW_SCRIPTS = _ROOT / ".github" / "scripts"


def _github_test(script: Path) -> str:
    """``branch-flow.sh`` is tested by ``test_branch_flow.py``."""
    return f"test_{script.stem.replace('-', '_')}.py"


class ScaffoldingTest(unittest.TestCase):
    """A new file must come with its test."""

    def test_every_module_has_a_test(self) -> None:
        """Also modules that only hold models."""
        missing: list[str] = []
        for folder, prefix in ((_SOURCE, ""), (_ROOT / "scripts", "scripts")):
            for module in folder.rglob("*.py"):
                if module.name == "__init__.py":
                    continue
                relative = prefix / module.relative_to(folder)
                if not (_TESTS / relative.parent / f"test_{module.name}").is_file():
                    missing.append(str(relative))
        for script in (_ROOT / "database").glob("*.sql"):
            if not (_TESTS / "database" / f"test_{script.stem[3:]}.py").is_file():
                missing.append(script.name)
        for script in _WORKFLOW_SCRIPTS.glob("*.sh"):
            if not (_TESTS / "github" / _github_test(script)).is_file():
                missing.append(f".github/scripts/{script.name}")

        self.assertEqual(sorted(missing), [])

    def test_no_test_without_a_module(self) -> None:
        """A test of a removed file goes with it."""
        stale: list[str] = []
        for test in _TESTS.rglob("test_*.py"):
            relative = test.relative_to(_TESTS)
            name = test.name.removeprefix("test_")
            if relative.parts[0] == "database" or name == "scaffolding.py":
                continue
            if relative.parts[0] == "github":
                # The workflows have a test for their rules, and each script its own.
                tests = {
                    _github_test(script) for script in _WORKFLOW_SCRIPTS.glob("*.sh")
                }
                if test.name not in tests | {"test_workflows.py"}:
                    stale.append(str(relative))
                continue
            folder = _ROOT if relative.parts[0] == "scripts" else _SOURCE
            if not (folder / relative.parent / name).is_file():
                stale.append(str(relative))

        self.assertEqual(sorted(stale), [])

    def test_packages_only_describe_themselves(self) -> None:
        """Code in an ``__init__.py`` would go untested."""
        for package in _SOURCE.rglob("__init__.py"):
            with self.subTest(package=str(package.relative_to(_SOURCE))):
                body = ast.parse(package.read_text("utf-8")).body
                code = [
                    node
                    for node in body
                    if not (
                        isinstance(node, ast.Expr)
                        and isinstance(node.value, ast.Constant)
                    )
                ]
                self.assertEqual(code, [])

    def test_packages_import(self) -> None:
        """Every package can be imported."""
        for package in sorted(_SOURCE.rglob("__init__.py")):
            parts = package.parent.relative_to(_SOURCE.parent).parts
            with self.subTest(package=".".join(parts)):
                __import__(".".join(parts))
