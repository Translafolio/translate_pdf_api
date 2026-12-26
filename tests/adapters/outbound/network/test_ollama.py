"""Only the local stack forwards Ollama's exact loopback URL."""

import unittest
from unittest.mock import patch

from translate_pdf_api.adapters.outbound.network.ollama import routed_url
from translate_pdf_api.domain.llm import LlmProvider


class OllamaRoutingTest(unittest.TestCase):
    @patch.dict("os.environ", DOCKER_LOCAL_OLLAMA="true")
    def test_exact_address(self) -> None:
        for host in ("localhost", "127.0.0.1"):
            for suffix in ("", "/"):
                url = f"http://{host}:11434{suffix}"
                self.assertEqual(
                    routed_url(LlmProvider.OLLAMA, url),
                    "http://host.docker.internal:11434",
                )
                self.assertEqual(routed_url(LlmProvider.OPENAI, url), url)
        for url in (None, "http://localhost:80", "http://localhost:11434/other"):
            self.assertEqual(routed_url(LlmProvider.OLLAMA, url), url)

    @patch.dict("os.environ", DOCKER_LOCAL_OLLAMA="false")
    def test_disabled(self) -> None:
        url = "http://localhost:11434"
        self.assertEqual(routed_url(LlmProvider.OLLAMA, url), url)
