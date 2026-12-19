"""Body of the health check."""

from typing import Literal

from .base import Schema


class HealthBody(Schema):
    """Says that everything works."""

    status: Literal["ok"]
