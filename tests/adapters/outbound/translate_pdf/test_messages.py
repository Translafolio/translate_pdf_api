"""The lines between the server and its SDK processes."""

from translate_pdf_api.adapters.outbound.translate_pdf import messages
from translate_pdf_api.domain.run import ProviderDiagnostic

from ....support.models import ModelTestCase


class MessagesTest(ModelTestCase):
    """Both sides must agree on every key."""

    def test_job(self) -> None:
        """What a translation process is told."""
        self.assert_fields(
            messages.DatabaseJson,
            {"host": str, "port": int, "database": str, "user": str, "password": str},
        )
        self.assert_fields(
            messages.ModelJson,
            {
                "model": str,
                "base_url": str | None,
                "verify_tls": bool,
                "api_key": str | None,
                "context_window_tokens": int | None,
                "max_output_tokens": int | None,
            },
        )
        self.assert_fields(
            messages.JobJson,
            {
                "database": messages.DatabaseJson,
                "cache_scope": str,
                "allow_private_hosts": bool,
                "models": dict[str, messages.ModelJson],
                "source_language": str,
                "target_language": str,
                "document_type": str,
                "ocr_engine": str,
                "ocr_quality": str,
                "pages": list[int] | None,
                "no_cache": bool,
                "render": messages.RenderJson | None,
            },
        )
        self.assert_fields(
            messages.RenderJson,
            {
                "run_id": str,
                "cache_key": str,
                "pages": list[int] | None,
                "edits": dict[str, messages.BlockEditJson],
                "base_size": int,
                "result": int,
            },
        )

    def test_extraction_job(self) -> None:
        """What an extraction process is told, without any setting it does not use."""
        self.assert_fields(
            messages.ExtractionJobJson,
            {
                "database": messages.DatabaseJson,
                "cache_scope": str,
                "allow_private_hosts": bool,
                "ocr_model": messages.ModelJson | None,
                "language": str,
                "document_type": str,
                "ocr_engine": str,
                "ocr_quality": str,
                "pages": list[int] | None,
                "no_cache": bool,
                "result": int,
            },
        )

    def test_updates(self) -> None:
        """What it answers."""
        self.assert_fields(
            messages.EventJson,
            {
                "type": str,
                "step": str | None,
                "page": int | None,
                "completed_pages": int | None,
                "cached_pages": int | None,
                "total_pages": int | None,
                "error": str | None,
                "tokens": list[messages.TokensJson],
            },
        )
        self.assert_fields(
            messages.TokensJson,
            {
                "step": str,
                "prompt_tokens": int,
                "completion_tokens": int,
                "calls": int,
                "unreported_calls": int,
            },
        )
        self.assert_fields(
            messages.ResultJson,
            {"cache_key": str, "sdk_run_id": int | None, "cache_hit": bool},
        )
        self.assert_fields(messages.RenderedJson, {"page_count": int})
        self.assert_fields(messages.PageJson, {"page": int, "text": str})
        self.assert_fields(
            messages.ExtractedJson, {"sdk_run_id": int, "cache_hit": bool}
        )
        self.assert_fields(
            messages.FailureJson,
            {"error": str, "kind": str, "diagnostic": ProviderDiagnostic},
        )
        self.assert_fields(
            messages.LogJson, {"logger": str, "level": int, "message": str}
        )
        self.assert_fields(
            messages.UpdateJson,
            {
                "event": messages.EventJson,
                "result": messages.ResultJson,
                "rendered": messages.RenderedJson,
                "extracted": messages.ExtractedJson,
                "failure": messages.FailureJson,
                "log": messages.LogJson,
            },
        )
        self.assertEqual(messages.UpdateJson.__required_keys__, frozenset())
        self.assert_fields(
            messages.InspectionJson,
            {"page_count": int | None, "problem": str | None},
        )
