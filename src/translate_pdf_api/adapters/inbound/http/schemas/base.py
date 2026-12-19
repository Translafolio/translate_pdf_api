"""What all request and response bodies have in common."""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints


class Schema(BaseModel):
    """A body that has exactly the fields of the contract."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


def _reject_control_characters(value: str) -> str:
    # Surrogates can't be encoded, and PostgreSQL does not store NUL.
    if any(unicodedata.category(character) in {"Cc", "Cs"} for character in value):
        raise ValueError("Control characters are not allowed")
    return value


# Put it after the limits of a field, or they are missing in the API's own schema.
NO_CONTROL_CHARACTERS = AfterValidator(_reject_control_characters)

# Surrounding spaces are removed before the length is checked.
type Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=255),
    NO_CONTROL_CHARACTERS,
]
type LanguageCode = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=35),
    NO_CONTROL_CHARACTERS,
]
