"""Turns every error into the one format of the contract."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from ....domain.errors import ApplicationError, ProblemCode
from .schemas.problem import FieldErrorBody, ProblemBody

logger = logging.getLogger(__name__)

_MEDIA_TYPE = "application/problem+json"

_STATUSES = {
    ProblemCode.UNAUTHENTICATED: 401,
    ProblemCode.INVALID_LOGIN: 401,
    ProblemCode.INVALID_RESET_LINK: 422,
    ProblemCode.SIGNUP_DISABLED: 403,
    ProblemCode.NOT_FOUND: 404,
    ProblemCode.RESULT_UNAVAILABLE: 404,
    ProblemCode.USERNAME_TAKEN: 409,
    ProblemCode.EMAIL_TAKEN: 409,
    ProblemCode.CREDENTIAL_NAME_TAKEN: 409,
    ProblemCode.CREDENTIAL_IN_USE: 409,
    ProblemCode.LLM_SETTINGS_REQUIRED: 409,
    ProblemCode.RUN_ACTIVE: 409,
    ProblemCode.RUN_FINISHED: 409,
    ProblemCode.TOO_MANY_ACTIVE_RUNS: 409,
    ProblemCode.RESULT_NOT_READY: 409,
    ProblemCode.STORAGE_FULL: 409,
    ProblemCode.FOLDER_NAME_TAKEN: 409,
    ProblemCode.TOO_MANY_FOLDERS: 409,
    ProblemCode.FILE_TOO_LARGE: 413,
    ProblemCode.REQUEST_TOO_LARGE: 413,
    ProblemCode.UNSUPPORTED_MEDIA_TYPE: 415,
    ProblemCode.INVALID_REQUEST: 422,
    ProblemCode.API_KEY_REQUIRED: 422,
    ProblemCode.ENDPOINT_NOT_ALLOWED: 422,
    ProblemCode.UNKNOWN_CREDENTIAL: 422,
    ProblemCode.INVALID_PDF: 422,
    ProblemCode.INVALID_IMAGE: 422,
    ProblemCode.UNKNOWN_LANGUAGE: 422,
    ProblemCode.PAGE_OUT_OF_RANGE: 422,
    ProblemCode.TOO_MANY_ATTEMPTS: 429,
    ProblemCode.TOO_MANY_STREAMS: 429,
    ProblemCode.INTERNAL_ERROR: 500,
    ProblemCode.UNAVAILABLE: 503,
}

type Responses = dict[int | str, dict[str, object]]


def problems(*statuses: int) -> Responses:
    """Describe the errors that a route can answer with."""
    return {
        status: {"description": "An error.", "content": {_MEDIA_TYPE: {}}}
        for status in statuses
    }


def install_problem_handlers(app: FastAPI) -> None:
    """Answer every error with a problem that holds nothing internal."""
    app.add_exception_handler(ApplicationError, _handle_application_error)
    app.add_exception_handler(RequestValidationError, _handle_invalid_request)
    app.add_exception_handler(HTTPException, _handle_http_error)
    app.add_exception_handler(Exception, _handle_crash)


def _respond(
    code: ProblemCode,
    title: str,
    *,
    status: int | None = None,
    errors: list[FieldErrorBody] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    status = status or _STATUSES[code]
    body = ProblemBody(title=title, status=status, code=code, errors=errors or [])
    return JSONResponse(
        body.model_dump(mode="json"),
        status_code=status,
        headers=headers,
        media_type=_MEDIA_TYPE,
    )


async def _handle_application_error(_: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, ApplicationError):
        raise error
    headers: dict[str, str] = {}
    if error.retry_after_seconds is not None:
        headers["Retry-After"] = str(error.retry_after_seconds)
    if _STATUSES[error.code] == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return _respond(
        error.code,
        error.title,
        errors=[
            FieldErrorBody(field=item.field, message=item.message)
            for item in error.errors
        ],
        headers=headers,
    )


async def _handle_invalid_request(_: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, RequestValidationError):
        raise error
    details = error.errors()
    if any(detail["loc"][0] == "path" for detail in details):
        # Something that can't be an ID does not exist.
        return _respond(ProblemCode.NOT_FOUND, "Not found")
    return _respond(
        ProblemCode.INVALID_REQUEST,
        "The request is invalid",
        errors=[
            FieldErrorBody(
                field=".".join(str(part) for part in detail["loc"][1:]),
                message=str(detail["msg"]),
            )
            for detail in details[:100]
        ],
    )


async def _handle_http_error(_: Request, error: Exception) -> JSONResponse:
    """Handle the framework's own errors, such as unknown paths."""
    if not isinstance(error, HTTPException):
        raise error
    headers = dict(error.headers) if error.headers else None
    if error.status_code == 400:
        # A body that can't be parsed at all.
        return _respond(ProblemCode.INVALID_REQUEST, "The request is invalid")
    if error.status_code == 404:
        return _respond(ProblemCode.NOT_FOUND, "Not found")
    if error.status_code == 413:
        return _respond(ProblemCode.REQUEST_TOO_LARGE, "The request is too large")
    return _respond(
        ProblemCode.INVALID_REQUEST,
        "The request is invalid",
        status=error.status_code,
        headers=headers,
    )


async def _handle_crash(_: Request, __: Exception) -> JSONResponse:
    # The web server logs the error itself.
    return _respond(ProblemCode.INTERNAL_ERROR, "Something went wrong")
