"""Folders for the files of a user."""

from uuid import UUID

from ..domain.folder import MAX_FOLDERS, Folder
from .ports import FolderStore


class Folders:
    """Manage a user's folders, and which files are in them."""

    def __init__(self, store: FolderStore) -> None:
        self._store = store

    def list_folders(self, user_id: UUID) -> list[Folder]:
        """Return the user's folders, by name."""
        return self._store.list_folders(user_id)

    def create(self, user_id: UUID, name: str) -> Folder:
        """Create a folder, unless its name is taken or there are too many."""
        return self._store.create_folder(user_id, name, MAX_FOLDERS)

    def rename(self, user_id: UUID, folder_id: UUID, name: str) -> Folder:
        """Rename one of the user's folders."""
        return self._store.rename_folder(user_id, folder_id, name)

    def delete(self, user_id: UUID, folder_id: UUID) -> None:
        """Delete a folder. Its files stay, in no folder."""
        self._store.delete_folder(user_id, folder_id)

    def move_file(self, user_id: UUID, file_id: UUID, folder_id: UUID | None) -> None:
        """Put a file into a folder, or take it out of its folder with None."""
        self._store.move_file(user_id, file_id, folder_id)
