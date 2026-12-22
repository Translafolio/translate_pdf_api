"""Forms are read piece by piece, onto disk."""

import unittest
from collections.abc import Iterable, Mapping
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import Request
from starlette.requests import ClientDisconnect
from starlette.types import Message

from translate_pdf_api.adapters.inbound.http import tool_form
from translate_pdf_api.adapters.inbound.http.tool_form import ToolForm, read_tool_form
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode

from ....support.models import ModelTestCase

_FORM = {"content-type": "multipart/form-data; boundary=edge"}
_MAX_FILES = 2
_MAX_BYTES = 1024 * 1024
_MAX_BODY_BYTES = _MAX_BYTES + 512 * 1024


def _part(name: str, content: bytes, more: str = "") -> bytes:
    head = f'--edge\r\nContent-Disposition: form-data; name="{name}"{more}\r\n\r\n'
    return head.encode() + content + b"\r\n"


_END = b"--edge--\r\n"


class ReadToolFormTest(unittest.IsolatedAsyncioTestCase):
    """Good, damaged and oversized forms."""

    def setUp(self) -> None:
        """An empty directory."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.received = 0

    async def _read(
        self,
        chunks: Iterable[bytes],
        headers: Mapping[str, str] = _FORM,
        *,
        is_whole: bool = True,
    ) -> ToolForm:
        waiting = iter(chunks)

        async def receive() -> Message:
            chunk = next(waiting, None)
            if chunk is not None:
                self.received += len(chunk)
                return {"type": "http.request", "body": chunk, "more_body": True}
            if is_whole:
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.disconnect"}

        raw = [(name.encode(), value.encode()) for name, value in headers.items()]
        request = Request({"type": "http", "headers": raw}, receive)
        return await read_tool_form(request, self.directory, _MAX_FILES, _MAX_BYTES)

    async def _refusal(
        self,
        chunks: Iterable[bytes],
        code: ProblemCode = ProblemCode.INVALID_REQUEST,
        headers: Mapping[str, str] = _FORM,
    ) -> str:
        """Return the field and message of a refusal, or its title without one."""
        with self.assertRaises(ApplicationError) as caught:
            await self._read(chunks, headers)
        error = caught.exception
        self.assertEqual(error.code, code)
        if not error.errors:
            return error.title
        [field] = error.errors
        return f"{field.field}: {field.message}"

    async def test_parts(self) -> None:
        """In any order and any pieces, with names of the server's own."""
        body = (
            _part("files", b"first\r\n--edg", '; filename="../../a.pdf"')
            + _part("options", b'{"a": 1}')
            + _part("files", b"")
            + _END
        )
        for size in (1, 7, len(body)):
            with self.subTest(size=size):
                form = await self._read(
                    body[start : start + size] for start in range(0, len(body), size)
                )

                self.assertEqual(form.options, b'{"a": 1}')
                self.assertEqual(
                    form.files, (self.directory / "0.pdf", self.directory / "1.pdf")
                )
                self.assertEqual(
                    [path.read_bytes() for path in form.files], [b"first\r\n--edg", b""]
                )

    async def test_no_files(self) -> None:
        """All inputs may be stored files."""
        form = await self._read([_part("options", b"{}"), _END])

        self.assertEqual(form, ToolForm(b"{}", ()))

    async def test_media_type(self) -> None:
        """Only a form."""
        for headers in ({}, {"content-type": "application/pdf"}, {"content-type": ""}):
            with self.subTest(headers=headers):
                self.assertEqual(
                    await self._refusal(
                        [b"a"], ProblemCode.UNSUPPORTED_MEDIA_TYPE, headers
                    ),
                    "Send the files as multipart/form-data",
                )
        self.assertEqual(self.received, 0)

    async def test_damaged(self) -> None:
        """The answer does not quote the form."""
        good = _part("options", b"{}")
        many = b"--edge\r\n" + b"a: b\r\n" * 100 + b"\r\n"
        for chunks, headers in (
            ([b"--edge\r\nno header\r\n\r\n"], _FORM),
            ([b"--edge??"], _FORM),
            ([many], _FORM),
            ([b"--edge\r\na: " + b"b" * 10_000], _FORM),
            ([good], {"content-type": f"multipart/form-data; boundary={'a' * 300}"}),
        ):
            with self.subTest(chunks=chunks[0][:20]):
                self.assertEqual(
                    await self._refusal(chunks, headers=headers),
                    "body: The form is damaged",
                )

    async def test_incomplete(self) -> None:
        """A form without its end may miss some of a file."""
        self.assertEqual(
            await self._refusal([_part("options", b"{}"), _part("files", b"%PDF")]),
            "body: The form is incomplete",
        )

    async def test_wrong_parts(self) -> None:
        """One `options` part, and nothing unknown."""
        options = _part("options", b"{}")
        expected = "body: Send one `options` part, and `files` parts"
        for chunks in (
            [options, options, _END],
            [options, _part("other", b""), _END],
            [b"--edge\r\nContent-Type: text/plain\r\n\r\n\r\n", _END],
            [b"--edge\r\nContent-Disposition: form-data\r\n\r\n\r\n", _END],
        ):
            with self.subTest(chunks=chunks[0][:40]):
                self.assertEqual(await self._refusal(chunks), expected)
        self.assertEqual(await self._refusal([_END]), "options: Field required")

    async def test_too_many_files(self) -> None:
        """The third is not even written."""
        body = [_part("files", b"a")] * (_MAX_FILES + 1)

        self.assertEqual(await self._refusal(body), "files: Send at most 2")
        self.assertEqual(len(list(self.directory.iterdir())), _MAX_FILES)

    async def test_long_options(self) -> None:
        """They are kept in memory, so they are short."""
        await self._read([_part("options", b" " * 64 * 1024), _END])

        self.assertEqual(
            await self._refusal([_part("options", b" " * (64 * 1024 + 1)), _END]),
            "options: The options are too long",
        )

    async def test_files_too_large(self) -> None:
        """All files together count, and the last allowed byte still fits."""
        half = b"a" * (_MAX_BYTES // 2)
        options = _part("options", b"{}")
        await self._read([options, _part("files", half), _part("files", half), _END])

        self.assertEqual(
            await self._refusal(
                [options, _part("files", half), _part("files", half + b"a"), _END],
                ProblemCode.FILE_TOO_LARGE,
            ),
            "The files must be at most 1 MiB together",
        )

    async def test_announced_size(self) -> None:
        """Too much is refused before anything is read."""
        length = {"content-length": str(_MAX_BODY_BYTES + 1)}

        await self._refusal([b"a"], ProblemCode.FILE_TOO_LARGE, _FORM | length)

        self.assertEqual(self.received, 0)

    async def test_endless_body(self) -> None:
        """What is around the files is counted too, also without a length."""
        for name, chunks in {
            "preamble": iter(lambda: b"a" * 64 * 1024, b""),
            "epilogue": iter(lambda: _part("options", b"{}") + _END, b""),
        }.items():
            with self.subTest(name=name):
                self.received = 0
                await self._refusal(chunks, ProblemCode.FILE_TOO_LARGE)
                self.assertLessEqual(self.received, _MAX_BODY_BYTES + 64 * 1024)

    async def test_client_leaves(self) -> None:
        """The file that was being received is closed."""
        with self.assertRaises(ClientDisconnect):
            await self._read(
                [_part("options", b"{}"), _part("files", b"a")], is_whole=False
            )


class ToolFormTest(ModelTestCase):
    """What the routes get."""

    def test_fields(self) -> None:
        """The options as they came, and paths."""
        self.assert_dataclass(ToolForm, {"options": bytes, "files": tuple[Path, ...]})
        self.assertEqual(tool_form.FORM_MEDIA_TYPE, "multipart/form-data")
