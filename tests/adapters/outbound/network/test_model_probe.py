"""Model-list requests are bounded and never follow redirects."""

import unittest
from unittest.mock import patch

from translate_pdf_api.adapters.outbound.network import model_probe
from translate_pdf_api.domain.llm import CredentialInput, LlmProvider


class ModelProbeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.connect = self.enterContext(patch("socket.create_connection"))
        self.tls = self.enterContext(patch("ssl.create_default_context")).return_value
        self.client = self.enterContext(
            patch.object(model_probe, "HTTPConnection")
        ).return_value
        self.response = self.client.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"data":[]}'

    def _probe(
        self, provider: LlmProvider = LlmProvider.OPENAI, verify: bool = True
    ) -> list[str] | None:
        base = (
            "http://example.org:11434"
            if provider is LlmProvider.OLLAMA
            else "https://example.org"
        )
        key = None if provider is LlmProvider.OLLAMA else "token"
        value = CredentialInput("name", provider, base, verify, key)
        return model_probe.probe(value, base, "8.8.8.8")

    def test_providers(self) -> None:
        self.assertEqual(self._probe(), [])
        self.connect.assert_called_once_with(("8.8.8.8", 443), timeout=5)
        self.client.request.assert_called_with(
            "GET",
            "/models",
            headers={"Authorization": "Bearer token", "Host": "example.org"},
        )
        self.assertEqual(self._probe(LlmProvider.ANTHROPIC, False), [])
        self.assertFalse(self.tls.check_hostname)
        self.response.read.return_value = b'{"models":[]}'
        self.assertEqual(self._probe(LlmProvider.GEMINI), [])
        self.assertEqual(self._probe(LlmProvider.OLLAMA, False), [])
        self.client.request.assert_called_with(
            "GET", "/api/tags", headers={"Host": "example.org:11434"}
        )

    def test_custom_model_ids(self) -> None:
        self.response.read.return_value = (
            b'{"data":[{"id":"z"},{"id":"vendor/a:free"},{"id":"z"},null,'
            b'{"name":"skip"},{"id":123},{"id":"bad name"},{"id":"token"}]}'
        )
        self.assertEqual(self._probe(), ["vendor/a:free", "z"])
        self.assertEqual(self._probe(LlmProvider.ANTHROPIC), [])
        default = CredentialInput("name", LlmProvider.OPENAI, None, True, "token")
        self.assertEqual(model_probe.probe(default, "https://api.openai.com/v1", "8.8.8.8"), [])

    def test_ollama_names(self) -> None:
        self.response.read.return_value = b'{"models":[{"name":"z:latest"},{"name":"z:latest"},{"model":"a/b:7b"},null,{},{"name":"bad name"},{"name":123}]}'
        self.assertEqual(self._probe(LlmProvider.OLLAMA, False), ["a/b:7b", "z:latest"])

    def test_failures(self) -> None:
        self.response.status = 302
        self.assertIsNone(self._probe())
        self.client.request.assert_called_once()
        self.response.status = 200
        for data in (b"{}", b"[]", b"invalid", b" " * (model_probe._LIMIT + 1)):
            self.response.read.return_value = data
            self.assertIsNone(self._probe())
        self.connect.side_effect = TimeoutError
        self.assertIsNone(self._probe())
