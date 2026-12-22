"""Build the PDFs and pictures that the QA folders upload.

Run it from the repo, with the API project's environment, which has PyMuPDF:

    uv run python qa/fixtures/make_fixtures.py
    uv run python qa/fixtures/make_fixtures.py --oversize 151

``--oversize`` also writes ``oversize.pdf`` with that many MiB. Use one MiB more than
the server's MAX_UPLOAD_MIB. ``qa/run.sh`` builds them all and deletes them after the run,
so none is ever committed.
"""

import struct
import sys
import zlib
from pathlib import Path

import pymupdf

HERE = Path(__file__).parent


def save(name: str, content: bytes) -> None:
    (HERE / name).write_bytes(content)


def text_pdf(pages: int, label: str) -> bytes:
    document = pymupdf.open()
    for number in range(1, pages + 1):
        page = document.new_page(width=300, height=400)
        page.insert_text((30, 60), f"{label} page {number}", fontsize=18)
        page.insert_text((30, 100), "The quick brown fox jumps.", fontsize=12)
    return document.tobytes(garbage=3, deflate=True)


def blank_pdf(pages: int, width: float = 200, height: float = 200) -> bytes:
    document = pymupdf.open()
    for _ in range(pages):
        document.new_page(width=width, height=height)
    return document.tobytes(garbage=3, deflate=True)


def encrypted_pdf(user_password: str | None) -> bytes:
    document = pymupdf.open()
    document.new_page().insert_text((30, 60), "secret")
    return document.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner-password",
        user_pw=user_password or "",
        permissions=0,
    )


def javascript_pdf() -> bytes:
    document = pymupdf.open()
    document.new_page().insert_text((30, 60), "open me")
    action = document.get_new_xref()
    document.update_object(action, "<</S/JavaScript/JS(app.alert\\(1\\))>>")
    document.xref_set_key(document.pdf_catalog(), "OpenAction", f"{action} 0 R")
    return document.tobytes()


def hidden_javascript_pdf() -> bytes:
    """A script inside the catalog itself, with its name partly escaped."""
    return raw_pdf(
        [
            b"<</Type/Catalog/Pages 2 0 R/OpenAction<</S/J#61vaScript/J#53(app.alert\\(1\\))>>>>",
            b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>",
        ]
    )


def raw_pdf(objects: list[bytes]) -> bytes:
    """Write objects 1..n with a correct cross-reference table."""
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<</Size %d/Root 1 0 R>>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % start
    return bytes(out)


def bomb_pdf(expanded_mib: int) -> bytes:
    """One page whose small content stream expands to a huge one."""
    compressor = zlib.compressobj(9)
    block = b" " * (1024 * 1024)
    stream = b"".join(compressor.compress(block) for _ in range(expanded_mib))
    stream += compressor.flush()
    return raw_pdf(
        [
            b"<</Type/Catalog/Pages 2 0 R>>",
            b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Contents 4 0 R>>",
            b"<</Length %d/Filter/FlateDecode>>\nstream\n" % len(stream)
            + stream
            + b"\nendstream",
        ]
    )


def links_pdf() -> bytes:
    """Text that a run of the ``document`` type keeps, so it needs no model."""
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 100), "https://example.com/first", fontsize=14)
    page.insert_text((72, 300), "https://example.com/second", fontsize=14)
    document.new_page().insert_text((72, 100), "1234 5678", fontsize=14)
    return document.tobytes(garbage=3, deflate=True)


def stream_object(content: bytes, entries: bytes = b"") -> bytes:
    packed = zlib.compress(content, 9)
    return (
        b"<<%s/Length %d/Filter/FlateDecode>>\nstream\n" % (entries, len(packed))
        + packed
        + b"\nendstream"
    )


def slow_page_pdf(depth: int) -> bytes:
    """A small page that takes very long to draw: each form draws the next ten times."""
    box = b"/MediaBox[0 0 600 800]"
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R%s/Contents 4 0 R" % box
        + b"/Resources<</XObject<</F 5 0 R>>>>>>",
        stream_object(b"/F Do"),
    ]
    form = b"/Type/XObject/Subtype/Form/BBox[0 0 600 800]"
    for number in range(6, 5 + depth):
        resources = b"/Resources<</XObject<</F %d 0 R>>>>" % number
        objects.append(stream_object(b"/F Do " * 10, form + resources))
    objects.append(stream_object(b"0 0 600 800 re f", form))
    return raw_pdf(objects)


def much_text_pdf(pages: int) -> bytes:
    """A small PDF with a lot of text, as its pages share one stream."""
    line = b"(" + b"lorem ipsum dolor sit amet " * 4 + b") Tj T*\n"
    kids = b" ".join(b"%d 0 R" % (5 + index) for index in range(pages))
    page = (
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R"
        b"/Resources<</Font<</F1 3 0 R>>>>>>"
    )
    return raw_pdf(
        [
            b"<</Type/Catalog/Pages 2 0 R>>",
            b"<</Type/Pages/Count %d/Kids[%s]>>" % (pages, kids),
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
            stream_object(b"BT /F1 1 Tf 1 TL 10 790 Td\n" + line * 10000 + b"ET"),
            *[page] * pages,
        ]
    )


def picture(file_type: str) -> bytes:
    pixels = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 60, 40))
    pixels.clear_with(200)
    return pixels.tobytes(file_type)


def picture_bomb(side: int) -> bytes:
    """A small one-bit PNG with a huge number of pixels."""

    def chunk(name: bytes, data: bytes) -> bytes:
        checksum = zlib.crc32(name + data)
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", checksum)

    header = struct.pack(">IIBBBBB", side, side, 1, 0, 0, 0, 0)
    compressor = zlib.compressobj(9)
    row = bytes(1 + (side + 7) // 8)
    pixels = b"".join(compressor.compress(row) for _ in range(side))
    pixels += compressor.flush()
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", pixels)
        + chunk(b"IEND", b"")
    )


def padded_pdf(label: str, size: int) -> bytes:
    """A valid PDF of about the given size, for the quota tests."""
    document = pymupdf.open()
    document.new_page().insert_text((30, 60), label)
    seed = (label * 64).encode()
    noise = bytearray()
    block = seed
    while len(noise) < size:
        block = __import__("hashlib").sha512(block).digest()
        noise += block
    document.embfile_add(label, bytes(noise[:size]))
    return document.tobytes()


def main() -> None:
    valid = text_pdf(1, "QA")
    save("valid_1p.pdf", valid)
    save("valid_1p_other.pdf", text_pdf(1, "Other"))
    save("valid_3p.pdf", text_pdf(3, "Three"))
    save("blank_1p.pdf", blank_pdf(1))
    save("blank_3p.pdf", blank_pdf(3))
    save("slow.pdf", text_pdf(1500, "Slow"))
    save("pages_1500.pdf", blank_pdf(1500))
    save("pages_1501.pdf", blank_pdf(1501))
    save("huge_page.pdf", blank_pdf(1, 14400, 14400))
    save("bomb.pdf", bomb_pdf(512))
    save("javascript.pdf", javascript_pdf())
    save("javascript_hidden.pdf", hidden_javascript_pdf())
    save("encrypted.pdf", encrypted_pdf("user-password"))
    save("owner_restricted.pdf", encrypted_pdf(None))
    save("links_2p.pdf", links_pdf())
    save("slow_page.pdf", slow_page_pdf(9))
    save("much_text.pdf", much_text_pdf(16))
    save("quota_a.pdf", padded_pdf("quota-a", 700 * 1024))
    save("quota_b.pdf", padded_pdf("quota-b", 700 * 1024))

    save("empty.pdf", b"")
    save("truncated.pdf", valid[: len(valid) // 2])
    save("no_eof.pdf", valid.rstrip().removesuffix(b"%%EOF"))
    save("header_only.pdf", b"%PDF-1.7\n%%EOF\n")
    save("leading_garbage.pdf", b"GIF89a-junk\n" + valid)
    save("trailing_garbage.pdf", valid + b"A" * 8192)
    save("version_1_8.pdf", b"%PDF-1.8" + valid[8:])
    save("broken_xref.pdf", valid.replace(b"startxref\n", b"startxref\n9"))
    save("html.pdf", b"%PDF-1.7\n<html><script>alert(1)</script></html>\n%%EOF\n")
    save("png.pdf", b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    save(
        "zero_pages.pdf",
        raw_pdf([b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[]/Count 0>>"]),
    )

    save("picture.png", picture("png"))
    save("picture.jpg", picture("jpg"))
    save("picture_bomb.png", picture_bomb(30000))

    if "--oversize" in sys.argv:
        mib = int(sys.argv[sys.argv.index("--oversize") + 1])
        with (HERE / "oversize.pdf").open("wb") as file:
            file.write(b"%PDF-1.7\n")
            for _ in range(mib):
                file.write(b"A" * (1024 * 1024))
            file.write(b"\n%%EOF\n")


if __name__ == "__main__":
    main()
