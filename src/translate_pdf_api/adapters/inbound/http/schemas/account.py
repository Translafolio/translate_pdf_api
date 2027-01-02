"""Bodies about accounts and sessions."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StrictBool

from .....domain.user import User
from .base import NO_CONTROL_CHARACTERS, Schema

# Not `type` statements: pydantic would then show the values in a repr.
NewPassword = Annotated[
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
Password = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        repr=False,
        json_schema_extra={"format": "password"},
    ),
    NO_CONTROL_CHARACTERS,
]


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
    password: NewPassword


class LoginBody(Schema):
    """A sign-in."""

    username: Annotated[
        str, Field(min_length=1, max_length=64), NO_CONTROL_CHARACTERS
    ]
    password: Password
    remember_me: StrictBool = False


class PasswordChangeBody(Schema):
    """A new password, confirmed with the current one."""

    current_password: Password
    new_password: NewPassword


class PasswordResetRequestBody(Schema):
    """The account's email, whether or not it exists."""

    email: Annotated[
        str,
        Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"),
        NO_CONTROL_CHARACTERS,
    ]


class PasswordResetConfirmationBody(Schema):
    """A reset link and the replacement password."""

    token: Annotated[str, Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]{43}$", repr=False)]
    new_password: NewPassword


class AccountDeletionBody(Schema):
    """The password that confirms the deletion of an account."""

    password: Password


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

    token: Annotated[str | None, Field(repr=False)]
    expires_at: datetime
