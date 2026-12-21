"""Uploaded PDFs."""

import asyncio
from pathlib import Path
from uuid import UUID

from ..domain.file import StorageQuota, StoredFile, StreamedDownload
from .ports import FileStore, PdfInspector


class Files:
    """Manage the PDFs of a user."""

    def __init__(
        self, store: FileStore, inspector: PdfInspector, quota: StorageQuota
    ) -> None:
        self._store = store
        self._inspector = inspector
        self._quota = quota

    async def upload(
        self, user_id: UUID, name: str, content: Path
    ) -> tuple[StoredFile, bool]:
        """Check a PDF completely, then return its file and whether it is new."""
        page_count = await self._inspector.count_pages(content)
        return await asyncio.to_thread(
            self._store.add_file, user_id, name, content, page_count, self._quota
        )

    def list_files(self, user_id: UUID, limit: int, before: UUID | None) -> list[StoredFile]:
        """Return the user's files, newest first."""
        return self._store.list_files(user_id, limit, before)

    def get(self, user_id: UUID, file_id: UUID) -> StoredFile:
        """Return one of the user's files."""
        return self._store.get_file(user_id, file_id)

    def download(self, user_id: UUID, file_id: UUID) -> StreamedDownload:
        """Return the original PDF."""
        return self._store.stream_content(user_id, file_id)

    def delete(self, user_id: UUID, file_id: UUID) -> None:
        """Delete a file and its runs; cached results stay for later runs."""
        self._store.delete_file(user_id, file_id)
