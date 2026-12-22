"""Uploaded PDFs."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID
from weakref import WeakValueDictionary

from ..domain.errors import not_found
from ..domain.file import (
    StorageQuota,
    StorageUsage,
    StoredFile,
    StreamedDownload,
    resolve_range,
)
from ..domain.file_filter import FileFilter
from .ports import FileStore, PdfInspector

# Thumbnails drawn at the same time; each reads a whole PDF.
_THUMBNAIL_SLOTS = 2


class Files:
    """Manage the PDFs of a user."""

    def __init__(
        self, store: FileStore, inspector: PdfInspector, quota: StorageQuota
    ) -> None:
        self._store = store
        self._inspector = inspector
        self._quota = quota
        self._thumbnail_slots = asyncio.Semaphore(_THUMBNAIL_SLOTS)
        # Each lasts for as long as a request of its user holds or awaits it.
        self._thumbnail_turns: WeakValueDictionary[UUID, asyncio.Lock] = (
            WeakValueDictionary()
        )

    async def upload(
        self, user_id: UUID, name: str, content: Path
    ) -> tuple[StoredFile, bool]:
        """Check a PDF completely, then return its file and whether it is new."""
        page_count = await self._inspector.count_pages(content)
        return await asyncio.to_thread(
            self._store.add_file, user_id, name, content, page_count, self._quota
        )

    def list_files(
        self,
        user_id: UUID,
        limit: int,
        before: UUID | None,
        file_filter: FileFilter | None = None,
    ) -> list[StoredFile]:
        """Return the user's files that match the filter, newest first."""
        return self._store.list_files(
            user_id, limit, before, file_filter or FileFilter()
        )

    def usage(self, user_id: UUID) -> StorageUsage:
        """Return what the user stores, next to the limits of the quota."""
        return StorageUsage(self._store.storage_totals(user_id), self._quota)

    def get(self, user_id: UUID, file_id: UUID) -> StoredFile:
        """Return one of the user's files."""
        return self._store.get_file(user_id, file_id)

    def download(
        self,
        user_id: UUID,
        file_id: UUID,
        requested: tuple[int | None, int | None] | None = None,
    ) -> StreamedDownload:
        """Return the original PDF, or the bytes a client asked for.

        `requested` holds the two ends of a range. When no byte of the PDF is in it,
        the whole PDF is returned, as HTTP allows.
        """
        if requested is None:
            return self._store.stream_content(user_id, file_id)
        file = self._store.get_file(user_id, file_id)
        part = resolve_range(requested[0], requested[1], file.size_bytes)
        return self._store.stream_content(user_id, file_id, part)

    async def thumbnail(self, user_id: UUID, file_id: UUID) -> bytes:
        """Return a picture of the original's first page, drawn once and kept.

        A failure is kept as well. Users take turns with themselves before they wait for
        a slot, so that none can take all slots with PDFs that are slow to draw.
        """
        image = await asyncio.to_thread(self._store.get_thumbnail, user_id, file_id)
        if image is not None:
            return image
        turn = self._thumbnail_turns.setdefault(user_id, asyncio.Lock())
        async with turn, self._thumbnail_slots:
            # Another request may have drawn it meanwhile.
            image = await asyncio.to_thread(
                self._store.get_thumbnail, user_id, file_id
            )
            if image is not None:
                return image
            with TemporaryDirectory(prefix="translate-pdf-api-") as directory:
                content = Path(directory) / "document.pdf"
                await asyncio.to_thread(self._copy_content, user_id, file_id, content)
                image = await self._inspector.draw_thumbnail(content)
            # Saved before the next request has its turn, which may be for the same PDF.
            await asyncio.to_thread(
                self._store.save_thumbnail, user_id, file_id, image
            )
        if image is None:
            raise not_found()
        return image

    def _copy_content(self, user_id: UUID, file_id: UUID, target: Path) -> None:
        """Write the original to a file, a piece at a time."""
        download = self._store.stream_content(user_id, file_id)
        with target.open("wb") as output:
            for chunk in download.chunks:
                output.write(chunk)

    def delete(self, user_id: UUID, file_id: UUID) -> None:
        """Delete a file and its runs; cached results stay for later runs."""
        self._store.delete_file(user_id, file_id)
