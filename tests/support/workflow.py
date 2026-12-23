"""Throwaway git repositories to run the scripts of ``.github/scripts`` on.

Each :class:`Sandbox` has a bare ``origin`` and a clone of it, and every command runs
with a clean environment: no credential, no global git settings, no network.
"""

import asyncio
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import NamedTuple

_SCRIPTS = Path(__file__).resolve().parents[2] / ".github" / "scripts"

_PYPROJECT = """[project]
name = "sandbox"
version = "{version}"
requires-python = ">=3.10"
dependencies = []
"""

_FAKE_DOCKER = """#!/usr/bin/env bash
# Records every call. The answer to an inspect comes from the sandbox.
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
if [[ "$1 $2 $3" == "buildx imagetools inspect" ]]; then
  cat "$FAKE_DOCKER_ANSWER"
  exit "$(cat "$FAKE_DOCKER_STATUS")"
fi
"""


class Result(NamedTuple):
    """What a command did."""

    code: int
    stdout: str
    stderr: str

    @property
    def text(self) -> str:
        """Everything it printed."""
        return self.stdout + self.stderr


async def _exec(
    args: list[str], cwd: Path, env: dict[str, str], stdin: bytes | None = None
) -> Result:
    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL if stdin is None else asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate(stdin)
    return Result(
        process.returncode or 0,
        stdout.decode("utf-8", "replace"),
        stderr.decode("utf-8", "replace"),
    )


class Sandbox:
    """A repository with an origin, and the folder everything else goes in."""

    def __init__(self, test: unittest.TestCase) -> None:
        folder = tempfile.TemporaryDirectory(prefix="workflow-")
        test.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.origin = self.root / "origin.git"
        self.work = self.root / "work"
        self.bin = self.root / "bin"
        self.output = self.root / "github-output"
        self.bin.mkdir()
        self.output.touch()
        uv = shutil.which("uv")
        if uv is None:
            raise unittest.SkipTest("uv is not installed")
        self.environment = {
            # The venv's bin holds the ``python`` that version.sh reads TOML with.
            "PATH": os.pathsep.join(
                [
                    str(self.bin),
                    str(Path(sys.executable).parent),
                    str(Path(uv).parent),
                    "/usr/bin",
                    "/bin",
                ]
            ),
            "HOME": str(self.root),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "UV_OFFLINE": "1",
            "UV_CACHE_DIR": str(self.root / "uv-cache"),
            "GITHUB_OUTPUT": str(self.output),
        }

    def run(
        self,
        args: list[str],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> Result:
        """Run a command with the clean environment and the given variables."""
        return asyncio.run(
            _exec(args, cwd or self.work, {**self.environment, **(env or {})})
        )

    def git(self, *args: str, cwd: Path | None = None) -> str:
        """Run git, which must succeed, and return what it printed."""
        result = self.run(["git", *args], cwd)
        if result.code:
            raise AssertionError(f"git {' '.join(args)}: {result.text}")
        return result.stdout.strip()

    def script(
        self, name: str, *args: str, env: dict[str, str] | None = None
    ) -> Result:
        """Run ``.github/scripts/<name>`` on the clone."""
        return self.run(["bash", str(_SCRIPTS / name), *args], env=env)

    def outputs(self) -> dict[str, str]:
        """The ``name=value`` lines the script gave to GitHub Actions."""
        found: dict[str, str] = {}
        name = ""
        lines: list[str] = []
        for line in self.output.read_text("utf-8").splitlines():
            if name:
                if line == "IMAGE_SH_EOF":
                    found[name] = "\n".join(lines)
                    name = ""
                else:
                    lines.append(line)
            elif "<<" in line:
                name = line.partition("<<")[0]
                lines = []
            else:
                key, _, value = line.partition("=")
                found[key] = value
        return found

    # Repositories

    def start(self, version: str) -> None:
        """An origin with main and develop at one commit, and a clone on develop."""
        self.git(
            "init", "--bare", "--initial-branch=main", str(self.origin), cwd=self.root
        )
        self.git("clone", str(self.origin), str(self.work), cwd=self.root)
        self.git("checkout", "-B", "main")
        self.write_version(version)
        self.run(["uv", "lock"])
        self.commit("chore: start")
        self.git("push", "origin", "main")
        self.git("checkout", "-b", "develop")
        self.git("push", "origin", "develop")

    def write_version(self, version: str) -> None:
        """Set the project's version, without a commit, and lock it."""
        (self.work / "pyproject.toml").write_text(
            _PYPROJECT.format(version=version), "utf-8"
        )
        if (self.work / "uv.lock").exists():
            self.run(["uv", "lock"])

    def version(self, ref: str | None = None) -> str:
        """The version in the working tree, or in a commit."""
        text = (
            self.git("show", f"{ref}:pyproject.toml")
            if ref
            else (self.work / "pyproject.toml").read_text("utf-8")
        )
        return next(
            line.split('"')[1]
            for line in text.splitlines()
            if line.startswith("version")
        )

    def commit(self, message: str, files: dict[str, str] | None = None) -> str:
        """Commit everything, after writing the given files. Returns the commit."""
        for name, content in (files or {}).items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, "utf-8")
        self.git("add", "--all")
        self.git("commit", "--message", message)
        return self.git("rev-parse", "HEAD")

    def release_version(self, branch: str, version: str) -> str:
        """Commit a new version on a branch, then come back to where it was."""
        before = self.git("rev-parse", "--abbrev-ref", "HEAD")
        self.git("checkout", branch)
        self.write_version(version)
        sha = self.commit(f"chore: version {version}")
        self.git("push", "origin", branch)
        self.git("checkout", before)
        return sha

    def install_fake_docker(self) -> Path:
        """A ``docker`` that records its calls. Returns the file with them."""
        docker = self.bin / "docker"
        docker.write_text(_FAKE_DOCKER, "utf-8")
        docker.chmod(0o755)
        log = self.root / "docker.log"
        log.touch()
        self.environment["FAKE_DOCKER_LOG"] = str(log)
        self.answer("", 1)
        return log

    def answer(self, text: str, status: int = 0) -> None:
        """What the fake ``docker buildx imagetools inspect`` prints and exits with."""
        (self.root / "answer").write_text(text, "utf-8")
        (self.root / "status").write_text(str(status), "utf-8")
        self.environment["FAKE_DOCKER_ANSWER"] = str(self.root / "answer")
        self.environment["FAKE_DOCKER_STATUS"] = str(self.root / "status")
