"""Local Compose routing for the host's Ollama server."""

from ....config import docker_local_ollama
from ....domain.llm import LlmProvider

DOCKER_HOST = "host.docker.internal"
OLLAMA_PORT = 11434


def routed_url(provider: LlmProvider | None, url: str | None) -> str | None:
    """Map only the standard Ollama loopback endpoint, never arbitrary host ports."""
    if (
        provider is LlmProvider.OLLAMA
        and url
        in {
            "http://localhost:11434",
            "http://localhost:11434/",
            "http://127.0.0.1:11434",
            "http://127.0.0.1:11434/",
        }
        and docker_local_ollama()
    ):
        return f"http://{DOCKER_HOST}:{OLLAMA_PORT}"
    return url
