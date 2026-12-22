"""Paged lists."""

from typing import Annotated, Protocol
from uuid import UUID

from fastapi import Query

type Limit = Annotated[int, Query(ge=1, le=200)]
type Offset = Annotated[int, Query(ge=0, le=1_000_000)]
type Cursor = Annotated[UUID | None, Query()]

DEFAULT_LIMIT = 50


class Identified(Protocol):
    """Something that a cursor can point to."""

    @property
    def id(self) -> UUID:
        """The ID, which also gives the order."""
        ...


def split_page[T: Identified](found: list[T], limit: int) -> tuple[list[T], UUID | None]:
    """Cut a list read with one item too many into a page and its next cursor."""
    page = found[:limit]
    return page, page[-1].id if len(found) > limit else None


def split_offset_page[T](
    found: list[T], limit: int, offset: int
) -> tuple[list[T], int | None]:
    """Cut a list read with one item too many into a page and its next offset."""
    return found[:limit], offset + limit if len(found) > limit else None
