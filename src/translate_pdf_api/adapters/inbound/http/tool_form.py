"""Forms with files, written to disk while they arrive."""

from dataclasses import dataclass
from pathlib import Path
from typing import IO

from fastapi import Request
from python_multipart import MultipartParser
from python_multipart.exceptions import FormParserError
from python_multipart.multipart import parse_options_header

from ....domain.errors import ApplicationError, FieldError, ProblemCode
from .middleware import content_length

FORM_MEDIA_TYPE = "multipart/form-data"

_MIB = 1024 * 1024
_MAX_OPTIONS_BYTES = 64 * 1024
# Room for the options and for what is around the files: boundaries, headers and names.
_MAX_EXTRA_BYTES = 512 * 1024


@dataclass(frozen=True)
class ToolForm:
    """The parts of a form. The files have fixed names, not those of the client."""

    options: bytes
    files: tuple[Path, ...]


async def read_tool_form(
    request: Request, directory: Path, max_files: int, max_bytes: int
) -> ToolForm:
    """Write the `files` parts to a directory and return them with the `options`.

    Raises as soon as there are too many files, or too many bytes in all of them.
    """
    media_type, parameters = parse_options_header(request.headers.get("content-type"))
    if media_type.decode("latin-1") != FORM_MEDIA_TYPE:
        raise ApplicationError(
            ProblemCode.UNSUPPORTED_MEDIA_TYPE, f"Send the files as {FORM_MEDIA_TYPE}"
        )
    max_body_bytes = max_bytes + _MAX_EXTRA_BYTES
    if (content_length(request.headers) or 0) > max_body_bytes:
        raise _too_large(max_bytes)
    parts = _Parts(directory, max_files, max_bytes)
    received = 0
    try:
        parser = MultipartParser(
            parameters.get(b"boundary", b""),
            {
                "on_header_field": parts.on_header_field,
                "on_header_value": parts.on_header_value,
                "on_header_end": parts.on_header_end,
                "on_headers_finished": parts.on_headers_finished,
                "on_part_data": parts.on_part_data,
                "on_part_end": parts.on_part_end,
                "on_end": parts.on_end,
            },
        )
        async for chunk in request.stream():
            received += len(chunk)
            if received > max_body_bytes:
                raise _too_large(max_bytes)
            parser.write(chunk)
    except FormParserError:
        # Its message can quote the request.
        raise _invalid("body", "The form is damaged") from None
    finally:
        parts.close()
    return parts.form()


class _Parts:
    """Keeps the options in memory and the files on disk, as the parser finds them."""

    def __init__(self, directory: Path, max_files: int, max_bytes: int) -> None:
        self._directory = directory
        self._max_files = max_files
        self._max_bytes = max_bytes
        self._remaining_bytes = max_bytes
        self._header_name = bytearray()
        self._header_value = bytearray()
        self._disposition = b""
        self._options = bytearray()
        self._has_options = False
        self._files: list[Path] = []
        # The file that is being received, or None during the options.
        self._file: IO[bytes] | None = None
        self._is_complete = False

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._header_name += data[start:end]

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._header_value += data[start:end]

    def on_header_end(self) -> None:
        if self._header_name.lower() == b"content-disposition":
            self._disposition = bytes(self._header_value)
        self._header_name.clear()
        self._header_value.clear()

    def on_headers_finished(self) -> None:
        _, parameters = parse_options_header(self._disposition)
        self._disposition = b""
        name = parameters.get(b"name")
        if name == b"options" and not self._has_options:
            self._has_options = True
        elif name == b"files":
            if len(self._files) == self._max_files:
                raise _invalid("files", f"Send at most {self._max_files}")
            # The PDF library wants this ending. Pictures are told by their content.
            path = self._directory / f"{len(self._files)}.pdf"
            self._files.append(path)
            self._file = path.open("wb")
        else:
            raise _invalid("body", "Send one `options` part, and `files` parts")

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._file is not None:
            self._remaining_bytes -= end - start
            if self._remaining_bytes < 0:
                raise _too_large(self._max_bytes)
            self._file.write(memoryview(data)[start:end])
        else:
            self._options += data[start:end]
            if len(self._options) > _MAX_OPTIONS_BYTES:
                raise _invalid("options", "The options are too long")

    def on_part_end(self) -> None:
        self.close()

    def on_end(self) -> None:
        self._is_complete = True

    def close(self) -> None:
        """Finish the current file, if there is one."""
        if self._file is not None:
            self._file.close()
            self._file = None

    def form(self) -> ToolForm:
        """Return the parts, or raise when some did not arrive."""
        if not self._is_complete:
            raise _invalid("body", "The form is incomplete")
        if not self._has_options:
            raise _invalid("options", "Field required")
        return ToolForm(bytes(self._options), tuple(self._files))


def _invalid(field: str, message: str) -> ApplicationError:
    return ApplicationError(
        ProblemCode.INVALID_REQUEST,
        "The request is invalid",
        errors=(FieldError(field, message),),
    )


def _too_large(max_bytes: int) -> ApplicationError:
    return ApplicationError(
        ProblemCode.FILE_TOO_LARGE,
        f"The files must be at most {max_bytes // _MIB} MiB together",
    )
