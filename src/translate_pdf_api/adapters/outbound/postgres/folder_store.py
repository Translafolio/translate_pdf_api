"""Folders in PostgreSQL."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID, uuid7

from psycopg2.errors import UniqueViolation

from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.folder import Folder
from .database import Database


class PostgresFolderStore:
    """Keep each user's folders, and which files are in them."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def list_folders(self, user_id: UUID) -> list[Folder]:
        """Return the user's folders, by name."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT d.id, d.name, count(f.id), d.created_at
                FROM api.folders d LEFT JOIN api.files f ON f.folder_id = d.id
                WHERE d.user_id = %s GROUP BY d.id ORDER BY d.name
                """,
                (user_id,),
            )
            return [Folder(*row) for row in cursor.fetchall()]

    def create_folder(self, user_id: UUID, name: str, max_folders: int) -> Folder:
        """Create a folder, unless its name is taken or there are too many."""
        folder_id = uuid7()
        with _unique_names(), self._database.transaction() as cursor:
            # Requests of one user take turns, so that they can't outrun the limit.
            cursor.execute(
                "SELECT 1 FROM api.users WHERE id = %s FOR NO KEY UPDATE", (user_id,)
            )
            if cursor.fetchone() is None:
                # The account was deleted meanwhile.
                raise ApplicationError(ProblemCode.UNAUTHENTICATED, "Sign in first")
            cursor.execute(
                """
                INSERT INTO api.folders (id, user_id, name)
                SELECT %(id)s, %(user)s, %(name)s
                WHERE (SELECT count(*) FROM api.folders WHERE user_id = %(user)s) < %(max)s
                RETURNING created_at
                """,
                {"id": folder_id, "user": user_id, "name": name, "max": max_folders},
            )
            row = cursor.fetchone()
        if row is None:
            raise ApplicationError(
                ProblemCode.TOO_MANY_FOLDERS, f"You can have {max_folders} folders"
            )
        return Folder(folder_id, name, 0, row[0])

    def rename_folder(self, user_id: UUID, folder_id: UUID, name: str) -> Folder:
        """Rename one of the user's folders."""
        with _unique_names(), self._database.transaction() as cursor:
            cursor.execute(
                """
                UPDATE api.folders d SET name = %s WHERE d.user_id = %s AND d.id = %s
                RETURNING d.id, d.name, (
                    SELECT count(*) FROM api.files f WHERE f.folder_id = d.id
                ), d.created_at
                """,
                (name, user_id, folder_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise not_found()
        return Folder(*row)

    def delete_folder(self, user_id: UUID, folder_id: UUID) -> None:
        """Delete a folder. The foreign key takes its files out of it."""
        with self._database.transaction() as cursor:
            cursor.execute(
                "DELETE FROM api.folders WHERE user_id = %s AND id = %s",
                (user_id, folder_id),
            )
            if cursor.rowcount == 0:
                raise not_found()

    def move_file(self, user_id: UUID, file_id: UUID, folder_id: UUID | None) -> None:
        """Put a file into a folder, or take it out of its folder with None."""
        with self._database.transaction() as cursor:
            if folder_id is not None:
                # Deleting a folder locks it before its files, so this does as well.
                cursor.execute(
                    """
                    SELECT 1 FROM api.folders WHERE user_id = %s AND id = %s
                    FOR KEY SHARE
                    """,
                    (user_id, folder_id),
                )
                if cursor.fetchone() is None:
                    raise not_found()
            cursor.execute(
                "UPDATE api.files SET folder_id = %s WHERE owner_id = %s AND id = %s",
                (folder_id, user_id, file_id),
            )
            if cursor.rowcount == 0:
                raise not_found()


@contextmanager
def _unique_names() -> Iterator[None]:
    """Report a name that another folder of the user has, whatever its case."""
    try:
        yield
    except UniqueViolation:
        raise ApplicationError(
            ProblemCode.FOLDER_NAME_TAKEN, "You already have a folder with this name"
        ) from None
