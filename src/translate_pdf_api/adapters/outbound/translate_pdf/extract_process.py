"""Process that reads the text of one PDF with the SDK.

Works like the translation process: an ExtractionJobJson line and then the PDF come
from standard input, and one UpdateJson per line goes out. The text itself is too long
for a line, so it goes to a file that the server opened.
"""

import json
import os
import sys

from translate_pdf.sdk.v1 import OcrProviderType, SdkConfig, TranslationSDK

from ....domain.run import RunError
from .messages import ExtractionJobJson, PageJson
from .translate_process import (
    FILE_NAME,
    database_config,
    guard_connections,
    ocr_config,
    report_failure,
    report_refused_url,
    start,
)


def main() -> None:
    """Read the PDF's text, and report the progress."""
    reporter = start()
    job: ExtractionJobJson = json.loads(sys.stdin.buffer.readline())
    content = sys.stdin.buffer.read()
    guard = guard_connections(allow_private_hosts=job["allow_private_hosts"])
    try:
        sdk = TranslationSDK(database_config(job["database"]), _config(job))
    except ValueError as error:
        report_refused_url(reporter, error)
        return
    try:
        extraction = sdk.extract_text(
            content, file_name=FILE_NAME, on_event=reporter.on_event
        )
    except BrokenPipeError:
        # The worker is gone, so nobody waits for the text.
        sys.exit(1)
    except Exception as error:
        report_failure(reporter, guard, error, RunError.INTERNAL_ERROR)
        raise SystemExit(1) from error
    pages: list[PageJson] = [
        {"page": page.page, "text": page.text} for page in extraction.pages
    ]
    with os.fdopen(job["result"], "w", encoding="utf-8") as result:
        json.dump(pages, result)
    reporter.write(
        {
            "extracted": {
                "sdk_run_id": extraction.run_id,
                "cache_hit": extraction.cached_pages == len(pages),
            }
        }
    )


def _config(job: ExtractionJobJson) -> SdkConfig:
    """Describe the OCR step. The settings of the others are never used."""
    pages = job["pages"]
    return SdkConfig(
        ocr_provider=OcrProviderType(job["ocr_engine"]),
        ocr=ocr_config(
            job["language"], job["ocr_quality"], job["document_type"], job["ocr_model"]
        ),
        no_cache=job["no_cache"],
        # The SDK's glossaries are shared, so a guess could apply another user's terms.
        guess_series=False,
        # Otherwise a result would tell that another user has the same PDF.
        cache_scope=job["cache_scope"],
        pages=None if pages is None else tuple(pages),
    )


if __name__ == "__main__":
    main()
