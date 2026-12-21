"""Checks of request and response bodies."""

import json
import unittest
from collections.abc import Mapping

from pydantic import BaseModel, ValidationError


class SchemaTestCase(unittest.TestCase):
    """Pin the fields of a body, and which values it takes."""

    def assert_fields(
        self, body: type[BaseModel], required: list[str], optional: Mapping[str, object]
    ) -> None:
        """Check the fields, which are required and the defaults of the others."""
        fields = body.model_fields
        self.assertEqual(
            [name for name, field in fields.items() if field.is_required()], required
        )
        self.assertEqual(
            {
                name: field.default
                for name, field in fields.items()
                if not field.is_required()
            },
            dict(optional),
        )

    def assert_accepts(
        self, body: type[BaseModel], base: Mapping[str, object], field: str, *values: object
    ) -> None:
        """Check that each value of a field is taken."""
        for value in values:
            with self.subTest(field=field, value=value):
                body.model_validate_json(_json(dict(base) | {field: value}))

    def assert_refuses(
        self, body: type[BaseModel], base: Mapping[str, object], field: str, *values: object
    ) -> None:
        """Check that each value of a field is refused, and not shown."""
        for value in values:
            with self.subTest(field=field, value=value):
                with self.assertRaises(ValidationError) as caught:
                    body.model_validate(dict(base) | {field: value})
                self.assertEqual(caught.exception.errors()[0]["loc"][:1], (field,))
                self.assertNotIn("input_value", str(caught.exception))


def _json(value: object) -> bytes:
    return json.dumps(value).encode()
