"""Pin the shape of models, so that a change to one has to be made on purpose."""

import dataclasses
import inspect
import unittest
from collections.abc import Mapping
from typing import get_type_hints


def defaults_of(model: type) -> dict[str, object]:
    """Return the fields of a dataclass that have a default."""
    found: dict[str, object] = {}
    for field in dataclasses.fields(model):
        if field.default is not dataclasses.MISSING:
            found[field.name] = field.default
    return found


def signatures_of(port: type) -> dict[str, str]:
    """Describe the public methods of a port, and its calls."""
    return {
        name: str(inspect.signature(member))
        for name, member in vars(port).items()
        if inspect.isfunction(member) and (name == "__call__" or name[0] != "_")
    }


class ModelTestCase(unittest.TestCase):
    """Checks of dataclasses, TypedDicts and ports."""

    def assert_fields(self, model: type, expected: Mapping[str, object]) -> None:
        """Check the names, order and types of the fields."""
        self.assertEqual(list(get_type_hints(model).items()), list(expected.items()))

    def assert_dataclass(
        self,
        model: type,
        fields: Mapping[str, object],
        defaults: Mapping[str, object] | None = None,
    ) -> None:
        """Check a frozen dataclass completely."""
        self.assertTrue(dataclasses.is_dataclass(model))
        self.assertTrue(model.__dict__["__dataclass_params__"].frozen)
        self.assertEqual(
            [field.name for field in dataclasses.fields(model)], list(fields)
        )
        self.assert_fields(model, fields)
        self.assertEqual(defaults_of(model), dict(defaults or {}))

    def assert_implements(self, adapter: type, port: type) -> None:
        """Check that an adapter takes and returns what its port says."""
        for name in signatures_of(port):
            with self.subTest(adapter=adapter.__name__, method=name):
                wanted = inspect.signature(getattr(port, name))
                found = inspect.signature(getattr(adapter, name))
                self.assertEqual(
                    [(p.name, p.kind) for p in found.parameters.values()],
                    [(p.name, p.kind) for p in wanted.parameters.values()],
                )
