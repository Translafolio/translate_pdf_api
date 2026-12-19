"""Settings of the SDK in a translation process."""

import unittest

from translate_pdf_api.adapters.outbound.translate_pdf.messages import (
    JobJson,
    ModelJson,
)
from translate_pdf_api.adapters.outbound.translate_pdf.translate_process import (
    _config,
)
from translate_pdf_api.domain.llm import LlmStep


def _job(series: str | None) -> JobJson:
    model: ModelJson = {
        "model": "openai/model",
        "base_url": None,
        "verify_tls": True,
        "api_key": None,
        "context_window_tokens": None,
        "max_output_tokens": None,
    }
    return {
        "database": {
            "host": "host",
            "port": 5432,
            "database": "name",
            "user": "user",
            "password": "",
        },
        "cache_scope": "user",
        "allow_private_hosts": False,
        "models": {step.value: model for step in LlmStep},
        "source_language": "eng",
        "target_language": "es-MX",
        "document_type": "document",
        "ocr_engine": "rapidocr",
        "ocr_quality": "medium",
        "pages": None,
        "series": series,
        "no_cache": False,
    }


class ConfigTest(unittest.TestCase):
    """Only the series that the user named may be used."""

    def test_never_guesses_the_series(self) -> None:
        """A guess could apply the glossary of another user."""
        for series in (None, "One Piece"):
            with self.subTest(series=series):
                config = _config(_job(series))
                self.assertFalse(config.guess_series)
                self.assertEqual(config.series, series)
