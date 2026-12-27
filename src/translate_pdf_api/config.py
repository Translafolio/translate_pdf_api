"""Application settings, read once from the environment at startup."""

import base64
import binascii
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

ENCRYPTION_KEY_BYTES = 32
# The SDK's own limit.
MAX_UPLOAD_MIB = 200
# 1 TiB.
MAX_USER_STORAGE_MIB = 1024 * 1024
_TOOL_VARIABLES = ("PATH", "TESSDATA_PREFIX", "SSL_CERT_FILE", "DOCKER_LOCAL_OLLAMA")


def docker_local_ollama() -> bool:
    """The local stack may route Ollama's loopback URL to the Docker host."""
    return os.environ.get("DOCKER_LOCAL_OLLAMA") == "true"


class ConfigurationError(RuntimeError):
    """A setting is missing or invalid. The message never holds its value."""


@dataclass(frozen=True)
class Config:
    """Validated settings shared by the API and the worker.

    Attributes:
        server_host: Address the API listens on.
        server_port: Port the API listens on.
        db_host: PostgreSQL host.
        db_port: PostgreSQL port.
        db_name: PostgreSQL database.
        db_user: Application role, which is not a superuser.
        db_password: Password of the application role.
        sdk_db_user: Role of the SDK processes, which can't read the API's own tables.
        sdk_db_password: Password of the SDK's role.
        broker_host: RabbitMQ host.
        broker_port: RabbitMQ port.
        broker_user: RabbitMQ user.
        broker_password: Password of the RabbitMQ user.
        credentials_key: AES-256 key that encrypts the users' LLM keys.
        signup_enabled: Whether anyone may create an account.
        allow_private_llm_hosts: Whether credentials may use local endpoints.
        max_upload_bytes: Largest PDF accepted.
        max_user_storage_bytes: What all files of one user may take up together.
        secure_cookies: Whether session cookies need HTTPS. Browsers count localhost.
        tool_environment: Variables that help child processes find their tools. These
            processes get no other variable, so they can't leak a secret.
    """

    server_host: str
    server_port: int
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str = field(repr=False)
    sdk_db_user: str
    sdk_db_password: str = field(repr=False)
    broker_host: str
    broker_port: int
    broker_user: str
    broker_password: str = field(repr=False)
    credentials_key: bytes = field(repr=False)
    signup_enabled: bool
    allow_private_llm_hosts: bool
    max_upload_bytes: int
    max_user_storage_bytes: int
    secure_cookies: bool
    tool_environment: Mapping[str, str]


def load_config(environment: Mapping[str, str] = os.environ) -> Config:
    """Build the settings, or raise ConfigurationError naming the bad variable."""
    return Config(
        server_host=environment.get("SERVER_HOST") or "127.0.0.1",
        server_port=_integer(environment, "SERVER_PORT", 8000, 65535),
        db_host=environment.get("DB_HOST") or "localhost",
        db_port=_integer(environment, "DB_PORT", 5432, 65535),
        db_name=_required(environment, "POSTGRES_DB"),
        db_user=_required(environment, "APP_USER"),
        db_password=_required(environment, "APP_PASSWORD"),
        sdk_db_user=_required(environment, "SDK_USER"),
        sdk_db_password=_required(environment, "SDK_PASSWORD"),
        broker_host=environment.get("RABBITMQ_HOST") or "localhost",
        broker_port=_integer(environment, "RABBITMQ_PORT", 5672, 65535),
        broker_user=_required(environment, "RABBITMQ_USER"),
        broker_password=_required(environment, "RABBITMQ_PASSWORD"),
        credentials_key=_encryption_key(environment, "CREDENTIALS_KEY"),
        signup_enabled=_boolean(environment, "SIGNUP_ENABLED", default=True),
        allow_private_llm_hosts=_boolean(
            environment, "ALLOW_PRIVATE_LLM_HOSTS", default=False
        ),
        max_upload_bytes=_integer(environment, "MAX_UPLOAD_MIB", 50, MAX_UPLOAD_MIB)
        * 1024
        * 1024,
        max_user_storage_bytes=_integer(
            environment, "MAX_USER_STORAGE_MIB", 1024, MAX_USER_STORAGE_MIB
        )
        * 1024
        * 1024,
        secure_cookies=_boolean(environment, "SECURE_COOKIES", default=True),
        tool_environment={
            name: environment[name] for name in _TOOL_VARIABLES if name in environment
        },
    )


def _required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name, "").strip()
    if not value:
        raise ConfigurationError(f"{name} is required")
    return value


def _integer(
    environment: Mapping[str, str], name: str, default: int, maximum: int
) -> int:
    value = environment.get(name, "").strip()
    if not value:
        return default
    if not (value.isascii() and value.isdigit()) or not 1 <= int(value) <= maximum:
        raise ConfigurationError(f"{name} must be a number from 1 to {maximum}")
    return int(value)


def _boolean(environment: Mapping[str, str], name: str, *, default: bool) -> bool:
    value = environment.get(name, "").strip().casefold()
    if not value:
        return default
    if value not in {"true", "false"}:
        raise ConfigurationError(f"{name} must be true or false")
    return value == "true"


def _encryption_key(environment: Mapping[str, str], name: str) -> bytes:
    try:
        key = base64.b64decode(_required(environment, name), validate=True)
    except binascii.Error:
        key = b""
    if len(key) != ENCRYPTION_KEY_BYTES:
        raise ConfigurationError(
            f"{name} must be {ENCRYPTION_KEY_BYTES} random bytes in base64"
        )
    return key
