"""Process that draws the first page of one stored PDF, given by path, as a JPEG.

It treats the file as hostile, so it limits itself before loading the PDF library.
"""

import os
import resource
import sys
from pathlib import Path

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
    """Write the JPEG to standard output, or exit with an error."""
    isolate(network=False, readable=[Path(sys.argv[1])])
    for limit, value in _LIMITS:
        resource.setrlimit(limit, (value, value))
    # The PDF library may print to standard output, so the picture gets a private copy.
    output = os.dup(1)
    os.dup2(2, 1)
    # Only this module, as the whole SDK takes seconds to load.
    from translate_pdf.shared.pdf.model.pdf_validation_error import PdfValidationError
    from translate_pdf.shared.pdf.utils.preview import render_pdf_preview

    try:
        image = render_pdf_preview(Path(sys.argv[1]))
    except PdfValidationError:
        sys.exit(1)
    with os.fdopen(output, "wb") as stream:
        stream.write(image)


if __name__ == "__main__":
    main()
