"""Errors as RFC 9457 describes them."""

from .....domain.errors import ProblemCode
from .base import Schema


class FieldErrorBody(Schema):
    """One invalid field."""

    field: str
    message: str


class ProblemBody(Schema):
    """An error that is safe to show."""

    title: str
    status: int
    code: ProblemCode
    errors: list[FieldErrorBody]
