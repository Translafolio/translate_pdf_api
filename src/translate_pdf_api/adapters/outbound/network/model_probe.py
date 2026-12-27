"""A bounded model-list request to a validated IP address, without redirects."""

import json
import re
import socket
import ssl
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit

from ....domain.llm import CredentialInput, LlmProvider

DEFAULT_BASES = {
    LlmProvider.OPENAI: "https://api.openai.com/v1",
    LlmProvider.ANTHROPIC: "https://api.anthropic.com",
    LlmProvider.GEMINI: "https://generativelanguage.googleapis.com",
    LlmProvider.MISTRAL: "https://api.mistral.ai/v1",
    LlmProvider.DEEPSEEK: "https://api.deepseek.com",
    LlmProvider.OPENROUTER: "https://openrouter.ai/api/v1",
    LlmProvider.GROQ: "https://api.groq.com/openai/v1",
    LlmProvider.XAI: "https://api.x.ai/v1",
    LlmProvider.TOGETHER_AI: "https://api.together.ai/v1",
    LlmProvider.FIREWORKS_AI: "https://api.fireworks.ai/inference/v1",
}
_LIMIT = 4 * 1024 * 1024


def _request(value: CredentialInput) -> tuple[str, dict[str, str], str]:
    key = value.api_key or ""
    if value.provider is LlmProvider.GEMINI:
        return "/v1beta/models", {"x-goog-api-key": key}, "models"
    if value.provider is LlmProvider.ANTHROPIC:
        return (
            "/v1/models",
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
            "data",
        )
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if value.provider is LlmProvider.OLLAMA:
        return "/api/tags", headers, "models"
    return "/models", headers, "data"


def probe(value: CredentialInput, base: str, address: str) -> list[str] | None:
    """Keep the original host for SNI and Host, connecting only to the checked IP."""
    url = urlsplit(base)
    host = str(url.hostname)
    port = url.port or (443 if url.scheme == "https" else 80)
    suffix, headers, field = _request(value)
    try:
        with closing(HTTPConnection(host, port, timeout=5)) as connection:
            connection.sock = socket.create_connection((address, port), timeout=5)
            if url.scheme == "https":
                context = ssl.create_default_context()
                if not value.verify_tls:
                    context.check_hostname = False
                    context.verify_mode = ssl.CERT_NONE
                connection.sock = context.wrap_socket(
                    connection.sock, server_hostname=host
                )
            headers["Host"] = url.netloc
            connection.request("GET", url.path.rstrip("/") + suffix, headers=headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    return None
                data = response.read(_LIMIT + 1)
                if len(data) > _LIMIT:
                    return None
                body = json.loads(data)
                entries = body.get(field) if isinstance(body, dict) else None
                if not isinstance(entries, list):
                    return None
                return _model_ids(value, entries)
    except OSError, HTTPException, ValueError, RecursionError:
        return None


def _model_ids(value: CredentialInput, entries: list[object]) -> list[str]:
    ollama = value.provider is LlmProvider.OLLAMA
    if not ollama and not (value.provider is LlmProvider.OPENAI and value.base_url):
        return []
    names: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = (entry.get("name") or entry.get("model")) if ollama else entry.get("id")
        if (
            isinstance(name, str)
            and re.fullmatch(r"[\x21-\x7E]{1,80}", name)
            and not (value.api_key and value.api_key in name)
        ):
            names.add(name)
    return sorted(names)
