"""Point the tests at their own servers, and refuse to run without them."""

import os
import socket
from pathlib import Path

import pytest

_ENV_FILE = Path(__file__).with_name("test.env")
_SERVERS = {"PostgreSQL": "TEST_DB_PORT", "RabbitMQ": "TEST_BROKER_PORT"}
_START = (
    "docker compose -p translate-pdf-api-tests --env-file tests/test.env "
    "up -d --wait postgres rabbitmq"
)


def _load_env_file() -> None:
    """Read tests/test.env. Variables that are already set win."""
    for line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip())


def _is_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


# Here rather than in a hook, so that it happens before any test module is imported.
_load_env_file()


def pytest_sessionstart(session: pytest.Session) -> None:
    """Stop at once when a test server is down, instead of skipping its tests."""
    down = [
        name
        for name, variable in _SERVERS.items()
        if not _is_listening(int(os.environ[variable]))
    ]
    if down:
        pytest.exit(
            f"Not running for the tests: {', '.join(down)}. Start them with:\n  {_START}",
            returncode=pytest.ExitCode.USAGE_ERROR,
        )
