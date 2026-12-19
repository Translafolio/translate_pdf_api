"""Check that the API does exactly what openapi/openapi.yaml says.

Fails when an operation, parameter, body or status code differs, or when the contract
has a request value without limits. Descriptions and examples may differ.
"""

import sys
from pathlib import Path

import yaml

from translate_pdf_api.adapters.inbound.http.app import API_PREFIX, create_app
from translate_pdf_api.adapters.inbound.http.schemas.problem import ProblemBody

type Json = dict[str, Json] | list[Json] | str | int | float | bool | None

_CONTRACT = Path(__file__).parents[1] / "openapi" / "openapi.yaml"
_METHODS = ("get", "post", "put", "patch", "delete")
# Words for people, which don't change what is accepted.
_PROSE = {"title", "description", "summary", "examples", "example", "writeOnly"}
_STRING_LIMITS = {"minLength", "maxLength"}
_NUMBER_LIMITS = {"minimum", "maximum"}
_LIST_LIMITS = {"minItems", "maxItems"}
_MAP_LIMITS = {"minProperties", "maxProperties"}


class Document:
    """An OpenAPI document whose references can be followed."""

    def __init__(self, content: Json, prefix: str = "") -> None:
        self._content = _mapping(content)
        self._prefix = prefix

    def operations(self) -> dict[str, Json]:
        """Describe every operation in one comparable form, by method and path."""
        found: dict[str, Json] = {}
        for path, item in _mapping(self._content["paths"]).items():
            shared = _list(_mapping(item).get("parameters", []))
            for method in _METHODS:
                if method in _mapping(item):
                    name = f"{method.upper()} {path.removeprefix(self._prefix)}"
                    found[name] = self._operation(
                        _mapping(_mapping(item)[method]), shared
                    )
        return found

    def schema(self, schema: Json) -> Json:
        """Inline references and spell equal schemas in the same way."""
        if isinstance(schema, list):
            return [self.schema(item) for item in schema]
        if not isinstance(schema, dict):
            return schema
        if "$ref" in schema:
            return self.schema(self._follow(schema))
        result = {key: value for key, value in schema.items() if key not in _PROSE}
        if result.get("default", "") is None:
            del result["default"]
        kinds = result.pop("type", None)
        if isinstance(kinds, list):
            # [string, null] is the short form of two alternatives.
            default = {"default": result.pop("default")} if "default" in result else {}
            options: list[Json] = [
                {"type": kind} if kind == "null" else {"type": kind, **result}
                for kind in kinds
            ]
            return self.schema({"anyOf": options, **default})
        if kinds is not None:
            result["type"] = kinds
        if "properties" in result:
            result["properties"] = {
                name: self.schema(value)
                for name, value in _mapping(result["properties"]).items()
            }
        for key in ("items", "additionalProperties", "anyOf"):
            if key in result:
                result[key] = self.schema(result[key])
        for key in ("required", "enum"):
            if key in result:
                result[key] = sorted(_list(result[key]), key=str)
        if "const" in result:
            result.pop("type", None)
        return result

    def _operation(self, operation: dict[str, Json], shared: list[Json]) -> Json:
        parameters: dict[str, Json] = {}
        for raw in (*shared, *_list(operation.get("parameters", []))):
            parameter = self._follow(_mapping(raw))
            key = f"{parameter['in']} {str(parameter['name']).casefold()}"
            schema = self.schema(parameter["schema"])
            if isinstance(schema, dict) and not parameter.get("required", False):
                schema = _without_null(schema)
            parameters[key] = {
                "required": parameter.get("required", False),
                "schema": schema,
            }
        responses: dict[str, Json] = {}
        for status, raw in _mapping(operation["responses"]).items():
            response = self._follow(_mapping(raw))
            if "HTTPValidationError" in str(response):
                # FastAPI adds its own error, which this API never sends.
                continue
            content = _mapping(response.get("content", {}))
            # All errors have one format, which is compared once.
            responses[str(status)] = (
                self._content_schemas(content)
                if str(status).startswith("2")
                else {media_type: None for media_type in content}
            )
        body = _mapping(operation.get("requestBody", {}))
        return {
            "operationId": operation["operationId"],
            "secured": operation.get("security", self._content.get("security")) != []
            and bool(operation.get("security", self._content.get("security"))),
            "parameters": parameters,
            "body": self._content_schemas(_mapping(body.get("content", {}))),
            "responses": responses,
        }

    def _content_schemas(self, content: dict[str, Json]) -> Json:
        return {
            media_type: self.schema(_mapping(value).get("schema"))
            for media_type, value in content.items()
        }

    def _follow(self, value: dict[str, Json]) -> dict[str, Json]:
        if "$ref" not in value:
            return value
        target: Json = self._content
        for part in str(value["$ref"]).removeprefix("#/").split("/"):
            target = _mapping(target)[part]
        siblings = {key: item for key, item in value.items() if key != "$ref"}
        return self._follow(_mapping(target)) | siblings


def _without_null(schema: dict[str, Json]) -> Json:
    """Drop the null that Python uses for an absent parameter."""
    options = [item for item in _list(schema.get("anyOf", [])) if item != {"type": "null"}]
    if len(options) != 1:
        return schema
    rest = {key: value for key, value in schema.items() if key != "anyOf"}
    return _mapping(options[0]) | rest


def _differences(contract: Json, api: Json, place: str) -> list[str]:
    if isinstance(contract, dict) and isinstance(api, dict):
        found: list[str] = []
        for key in sorted(contract.keys() | api.keys()):
            here = f"{place} > {key}"
            if key not in api:
                found.append(f"{here}: only in the contract")
            elif key not in contract:
                found.append(f"{here}: only in the API")
            else:
                found.extend(_differences(contract[key], api[key], here))
        return found
    if isinstance(contract, list) and isinstance(api, list) and len(contract) == len(api):
        return [
            difference
            for index, (left, right) in enumerate(zip(contract, api, strict=True))
            for difference in _differences(left, right, f"{place}[{index}]")
        ]
    return [] if contract == api else [f"{place}: contract {contract!r}, API {api!r}"]


def _missing_limits(schema: Json, place: str) -> list[str]:
    """Find request values whose size the contract leaves open."""
    if not isinstance(schema, dict):
        return []
    kind = schema.get("type")
    needed: set[str] = set()
    if kind == "string" and "enum" not in schema:
        # An upload has the limit of the MAX_UPLOAD_MIB setting.
        fixed_size = schema.get("format") in {"uuid", "binary"}
        needed = set() if fixed_size else _STRING_LIMITS
    elif kind in {"integer", "number"}:
        needed = _NUMBER_LIMITS
    elif kind == "array":
        needed = _LIST_LIMITS
    elif kind == "object" and "properties" not in schema:
        needed = _MAP_LIMITS
    found = [f"{place}: no {limit}" for limit in sorted(needed - schema.keys())]
    for name, value in _mapping(schema.get("properties", {})).items():
        found += _missing_limits(value, f"{place} > {name}")
    for key in ("items", "additionalProperties"):
        found += _missing_limits(schema.get(key), f"{place} > {key}")
    for option in _list(schema.get("anyOf", [])):
        found += _missing_limits(option, place)
    return found


def _mapping(value: Json) -> dict[str, Json]:
    if not isinstance(value, dict):
        raise TypeError("Expected an object in the OpenAPI document")
    return value


def _list(value: Json) -> list[Json]:
    if not isinstance(value, list):
        raise TypeError("Expected a list in the OpenAPI document")
    return value


def main() -> None:
    """Compare both documents and report every difference."""
    raw: Json = yaml.safe_load(_CONTRACT.read_text("utf-8"))
    contract = Document(raw)
    api = Document(create_app().openapi(), API_PREFIX)
    expected = contract.operations()
    found = _differences(expected, api.operations(), "API")
    problem = ProblemBody.model_json_schema()
    definitions = problem.pop("$defs")
    code = Document({"paths": {}, "$defs": definitions}).schema(problem)
    found += _differences(
        contract.schema({"$ref": "#/components/schemas/Problem"}), code, "Problem"
    )
    for name, operation in expected.items():
        request = _mapping(operation)
        for key, parameter in _mapping(request["parameters"]).items():
            found += _missing_limits(_mapping(parameter)["schema"], f"{name} > {key}")
        for schema in _mapping(request["body"]).values():
            found += _missing_limits(schema, f"{name} > body")
    if found:
        sys.exit("\n".join(found))
    print(f"The API matches the contract ({len(expected)} operations)")


if __name__ == "__main__":
    main()
