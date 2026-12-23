"""Process that checks one uploaded PDF, given by path, and writes what it found.

It treats the file as hostile, so it limits itself before loading the PDF library.
"""

import json
import os
import resource
import sys
from pathlib import Path

from .messages import InspectionJson
from .pdf_javascript import JAVASCRIPT_PROBLEM, has_javascript
from .sandbox import isolate

_MIB = 1024 * 1024
_LIMITS = (
    (resource.RLIMIT_AS, 2048 * _MIB),
    (resource.RLIMIT_CPU, 60),
    (resource.RLIMIT_CORE, 0),
    (resource.RLIMIT_FSIZE, 0),
    (resource.RLIMIT_NOFILE, 64),
)


def main() -> None:
    """Check the PDF completely and write an InspectionJson."""
    isolate(network=False, readable=[Path(sys.argv[1])])
    for limit, value in _LIMITS:
        resource.setrlimit(limit, (value, value))
    # The PDF library may print to standard output, so the answer gets a private copy.
    output = os.dup(1)
    os.dup2(2, 1)
    # Only this module, as the whole SDK takes seconds to load.
    from translate_pdf.shared.pdf.model.pdf_validation_error import PdfValidationError
    from translate_pdf.shared.pdf.utils.validation import validate_pdf

    found: InspectionJson
    path = Path(sys.argv[1])
    try:
        found = {"page_count": validate_pdf(path), "problem": None}
        if has_javascript(path):
            found = {"page_count": None, "problem": JAVASCRIPT_PROBLEM}
    except PdfValidationError as error:
        # The SDK's own fixed messages, which never hold document data.
        found = {"page_count": None, "problem": str(error)}
    os.write(output, json.dumps(found).encode("utf-8"))


if __name__ == "__main__":
    main()
