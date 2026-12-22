"""Bodies about accounts and sessions."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StrictBool

from .....domain.user import User
from .base import NO_CONTROL_CHARACTERS, Schema


class SignUpBody(Schema):
    """A new account."""

    username: Annotated[
        str, Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    ]
    email: Annotated[
        str,
        Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"),
        NO_CONTROL_CHARACTERS,
    ]
    password: Annotated[
        str,
        Field(
            min_length=12,
            max_length=128,
            # Not only spaces.
            pattern=r"\S",
            repr=False,
            json_schema_extra={"format": "password"},
        ),
        NO_CONTROL_CHARACTERS,
    ]


class LoginBody(Schema):
    """A sign-in."""

    username: Annotated[
        str, Field(min_length=1, max_length=64), NO_CONTROL_CHARACTERS
    ]
    password: Annotated[
        str,
        Field(
            min_length=1,
            max_length=128,
            repr=False,
            json_schema_extra={"format": "password"},
        ),
        NO_CONTROL_CHARACTERS,
    ]
    remember_me: StrictBool = False


class AccountDeletionBody(Schema):
    """The password that confirms the deletion of an account."""

    password: Annotated[
        str,
        Field(
            min_length=1,
            max_length=128,
            repr=False,
            json_schema_extra={"format": "password"},
        ),
        NO_CONTROL_CHARACTERS,
    ]


class UserBody(Schema):
    """An account, as its owner sees it."""

    id: UUID
    username: str
    email: str
    created_at: datetime

    @classmethod
    def from_domain(cls, user: User) -> Self:
        """Describe an account."""
        return cls(
            id=user.id,
            username=user.username,
            email=user.email,
            created_at=user.created_at,
        )


class SessionBody(Schema):
    """A new session with its token."""

    token: Annotated[str, Field(repr=False)]
    expires_at: datetime
