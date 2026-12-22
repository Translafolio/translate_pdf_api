"""What the HTTP routes need, and how they get it."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ....application.accounts import Accounts, unauthenticated
from ....application.editing import TextEditing
from ....application.files import Files
from ....application.folders import Folders
from ....application.languages import Languages
from ....application.live import LiveRuns
from ....application.llm import LlmConfiguration
from ....application.runs import Runs
from ....application.text_extractions import TextExtractions
from ....application.token_usage import TokenUsageReport
from ....application.tools import Tools
from ....domain.user import Session
from .spool import Spool


@dataclass(frozen=True)
class Services:
    """The use cases, created once at startup."""

    accounts: Accounts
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
    services: ServicesDependency,
    authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Session:
    """Return the session of the request's token, or answer 401."""
    if authorization is None:
        raise unauthenticated()
    return services.accounts.authenticate(authorization.credentials)


type SessionDependency = Annotated[Session, Depends(get_session)]


async def authenticate_request(request: Request) -> Session:
    """Do what ``get_session`` does, for code that runs outside the dependencies."""
    return await run_in_threadpool(
        get_session, get_services(request), await _bearer(request)
    )
