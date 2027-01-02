"""What the HTTP routes need, and how they get it."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ....application.accounts import Accounts, unauthenticated
from ....application.editing import TextEditing
from ....application.files import Files
from ....application.folders import Folders
from ....application.languages import Languages
from ....application.live import LiveRuns
from ....application.llm import LlmConfiguration
from ....application.password_recovery import PasswordRecovery
from ....application.runs import Runs
from ....application.text_extractions import TextExtractions
from ....application.token_usage import TokenUsageReport
from ....application.tools import Tools
from ....domain.user import Session
from .spool import Spool

_TRANSPORT_HEADER = "Session-Transport"


class SessionTransport(StrEnum):
    """How a client gets its session token, and sends it."""

    BEARER = "bearer"
    COOKIE = "cookie"


class SessionCookie:
    """The cookie that holds a browser's session token, out of reach of its scripts.

    It only counts in requests with the header ``Session-Transport: cookie``. Another site
    can make a browser send cookies, but not this header, as the API lets no other origin
    (CORS) add headers of its own.
    """

    def __init__(self, *, secure: bool) -> None:
        self._secure = secure
        # Browsers only take this prefix from HTTPS and for one host, so that no other
        # subdomain can plant a session.
        self._name = "__Host-session" if secure else "session"

    def read(self, request: Request) -> str | None:
        """Return the token of a request that may use its cookie."""
        if request.headers.get(_TRANSPORT_HEADER) != SessionTransport.COOKIE:
            return None
        return request.cookies.get(self._name)

    def write(self, response: Response, token: str, session: Session) -> None:
        """Keep a token in the browser for as long as its session lasts."""
        response.set_cookie(
            self._name,
            token,
            expires=session.expires_at,
            path="/",
            secure=self._secure,
            httponly=True,
            samesite="strict",
        )

    def clear(self, response: Response) -> None:
        """Remove the token from the browser."""
        response.delete_cookie(
            self._name,
            path="/",
            secure=self._secure,
            httponly=True,
            samesite="strict",
        )


@dataclass(frozen=True)
class Services:
    """The use cases, created once at startup."""

    accounts: Accounts
    password_recovery: PasswordRecovery | None
    llm: LlmConfiguration
    files: Files
    folders: Folders
    runs: Runs
    token_usage: TokenUsageReport
    editing: TextEditing
    text_extractions: TextExtractions
    live: LiveRuns
    languages: Languages
    tools: Tools
    is_healthy: Callable[[], bool]
    max_upload_bytes: int
    # Uploads that are checked, and results that are in memory, at the same time.
    upload_slots: asyncio.Semaphore
    result_slots: asyncio.Semaphore
    spool: Spool
    session_cookie: SessionCookie


def get_services(request: Request) -> Services:
    """Return the use cases."""
    services: Services = request.app.state.services
    return services


type ServicesDependency = Annotated[Services, Depends(get_services)]

_bearer = HTTPBearer(
    scheme_name="bearerAuth",
    description="The token returned by `POST /sessions`.",
    auto_error=False,
)


def get_session(
    request: Request,
    services: ServicesDependency,
    authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Session:
    """Return the session of the request's token, or answer 401."""
    token = (
        services.session_cookie.read(request)
        if authorization is None
        else authorization.credentials
    )
    if token is None:
        raise unauthenticated()
    return services.accounts.authenticate(token)


type SessionDependency = Annotated[Session, Depends(get_session)]


async def authenticate_request(request: Request) -> Session:
    """Do what ``get_session`` does, for code that runs outside the dependencies."""
    return await run_in_threadpool(
        get_session, request, get_services(request), await _bearer(request)
    )
