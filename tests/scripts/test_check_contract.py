"""The comparison of the API with its contract."""

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts import check_contract
from scripts.check_contract import Document, Json

from ..support.scripts import run_as_script


def _document(**content: Json) -> Document:
    return Document({"paths": {}, **content})


class ContractTest(unittest.TestCase):
    """The real contract."""

    def test_api_matches(self) -> None:
        """All 51 operations."""
        output = io.StringIO()
        with redirect_stdout(output):
            check_contract.main()

        self.assertEqual(
            output.getvalue(), "The API matches the contract (51 operations)\n"
        )

    def test_as_a_script(self) -> None:
        """``python -m`` runs the check."""
        with redirect_stdout(io.StringIO()) as output:
            run_as_script("scripts.check_contract")

        self.assertIn("matches", output.getvalue())

    def test_differences_fail(self) -> None:
        """A changed limit is reported with its place."""
        contract = yaml.safe_load(check_contract._CONTRACT.read_text("utf-8"))
        schema = contract["components"]["schemas"]["Problem"]
        schema["properties"]["title"] = {"type": "integer"}

        with (
            patch.object(yaml, "safe_load", return_value=contract),
            self.assertRaises(SystemExit) as caught,
        ):
            check_contract.main()

        self.assertIn("Problem > properties > title", str(caught.exception.code))

    def test_missing_limits_fail(self) -> None:
        """A request value without limits is reported."""
        with (
            patch.object(
                check_contract, "_missing_limits", return_value=["x: no maxLength"]
            ),
            self.assertRaises(SystemExit) as caught,
        ):
            check_contract.main()

        self.assertIn("x: no maxLength", str(caught.exception.code))

    def test_location(self) -> None:
        """The file that is the source of truth."""
        self.assertEqual(
            check_contract._CONTRACT,
            Path(__file__).parents[2] / "openapi" / "openapi.yaml",
        )


class DocumentTest(unittest.TestCase):
    """Equal schemas are spelled in one way."""

    def test_references_and_prose(self) -> None:
        """References are inlined and words for people dropped."""
        document = _document(
            components={"A": {"type": "string", "description": "d", "default": None}}
        )

        self.assertEqual(
            document.schema([{"$ref": "#/components/A", "title": "t"}, 1]),
            [{"type": "string"}, 1],
        )

    def test_nullable(self) -> None:
        """A list of types is the same as alternatives."""
        schema: Json = {"type": ["string", "null"], "maxLength": 2, "default": "a"}

        self.assertEqual(
            _document().schema(schema),
            {
                "anyOf": [{"type": "string", "maxLength": 2}, {"type": "null"}],
                "default": "a",
            },
        )
        self.assertEqual(
            _document().schema({"type": ["null"]}), {"anyOf": [{"type": "null"}]}
        )

    def test_nested(self) -> None:
        """Parts are spelled alike, and order does not matter where it should not."""
        schema: Json = {
            "type": "object",
            "properties": {"a": {"const": "x", "type": "string"}},
            "items": {"title": "t"},
            "additionalProperties": False,
            "required": ["b", "a"],
            "enum": [2, 1],
        }

        self.assertEqual(
            _document().schema(schema),
            {
                "type": "object",
                "properties": {"a": {"const": "x"}},
                "items": {},
                "additionalProperties": False,
                "required": ["a", "b"],
                "enum": [1, 2],
            },
        )

    def test_operations(self) -> None:
        """Parameters, bodies, security and responses."""
        document = Document(
            {
                "security": [{"token": []}],
                "components": {"Id": {"in": "path", "name": "Id", "schema": {}}},
                "paths": {
                    "/v1/a": {
                        "parameters": [{"$ref": "#/components/Id"}],
                        "get": {
                            "operationId": "a",
                            "parameters": [
                                {
                                    "in": "query",
                                    "name": "q",
                                    "schema": {
                                        "anyOf": [{"type": "string"}, {"type": "null"}]
                                    },
                                }
                            ],
                            "requestBody": {"content": {"x/y": {"schema": {}}}},
                            "responses": {
                                "200": {"content": {"x/y": {"schema": {}}}},
                                "404": {"content": {"x/z": {}}},
                                "422": {"$ref": "HTTPValidationError"},
                            },
                        },
                        "post": {
                            "operationId": "b",
                            "security": [],
                            "responses": {},
                        },
                    }
                },
            },
            "/v1",
        )
        with patch.object(
            document,
            "_follow",
            side_effect=lambda value: {"in": "path", "name": "Id", "schema": {}}
            if value.get("$ref") == "#/components/Id"
            else value,
        ):
            operations = document.operations()

        self.assertEqual(
            operations,
            {
                "GET /a": {
                    "operationId": "a",
                    "secured": True,
                    "parameters": {
                        "path id": {"required": False, "schema": {}},
                        "query q": {"required": False, "schema": {"type": "string"}},
                    },
                    "body": {"x/y": {}},
                    "responses": {"200": {"x/y": {}}, "404": {"x/z": None}},
                },
                "POST /a": {
                    "operationId": "b",
                    "secured": False,
                    "parameters": {"path id": {"required": False, "schema": {}}},
                    "body": {},
                    "responses": {},
                },
            },
        )

    def test_follow_with_siblings(self) -> None:
        """Keys next to a reference win."""
        document = _document(a={"type": "string", "x": 1})

        self.assertEqual(
            document._follow({"$ref": "#/a", "x": 2}), {"type": "string", "x": 2}
        )


class HelperTest(unittest.TestCase):
    """The comparison itself."""

    def test_without_null(self) -> None:
        """Only when one alternative is left."""
        both: dict[str, Json] = {"anyOf": [{"type": "a"}, {"type": "b"}]}

        self.assertEqual(check_contract._without_null(both), both)

    def test_differences(self) -> None:
        """Keys on one side, lengths and values."""
        self.assertEqual(
            check_contract._differences(
                {"a": 1, "b": [1, 2], "c": [1]}, {"b": [1, 3], "c": [], "d": 1}, "x"
            ),
            [
                "x > a: only in the contract",
                "x > b[1]: contract 2, API 3",
                "x > c: contract [1], API []",
                "x > d: only in the API",
            ],
        )

    def test_missing_limits(self) -> None:
        """Every kind of value, also nested."""
        schema: Json = {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "id": {"type": "string", "format": "uuid"},
                "choice": {"type": "string", "enum": ["a"]},
                "number": {"type": "integer", "minimum": 0},
                "list": {"type": "array", "items": {"type": "number"}},
                "map": {
                    "type": "object",
                    "additionalProperties": {"anyOf": [{"type": "string"}]},
                },
            },
        }

        self.assertEqual(
            check_contract._missing_limits(schema, "b"),
            [
                "b > text: no maxLength",
                "b > text: no minLength",
                "b > number: no maximum",
                "b > list: no maxItems",
                "b > list: no minItems",
                "b > list > items: no maximum",
                "b > list > items: no minimum",
                "b > map: no maxProperties",
                "b > map: no minProperties",
                "b > map > additionalProperties: no maxLength",
                "b > map > additionalProperties: no minLength",
            ],
        )

    def test_wrong_shapes(self) -> None:
        """A document that is not OpenAPI."""
        with self.assertRaises(TypeError):
            check_contract._mapping([])
        with self.assertRaises(TypeError):
            check_contract._list({})
