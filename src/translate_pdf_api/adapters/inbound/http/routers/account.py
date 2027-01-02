"""Routes for accounts and sessions."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Header, Request, Response

from .....domain.errors import ApplicationError, ProblemCode
from ..authenticated_route import AuthenticatedRoute
from ..problems import problems
from ..schemas.account import (
    AccountDeletionBody,
    LoginBody,
    PasswordChangeBody,
    PasswordResetConfirmationBody,
    PasswordResetRequestBody,
    SessionBody,
    SignUpBody,
    UserBody,
)
from ..services import ServicesDependency, SessionDependency, SessionTransport

router = APIRouter(tags=["Account"], route_class=AuthenticatedRoute)


@router.post(
    "/password-resets",
    operation_id="requestPasswordReset",
    status_code=202,
    response_class=Response,
    responses=problems(413, 422, 503),
)
def request_password_reset(
    body: PasswordResetRequestBody,
    request: Request,
    background_tasks: BackgroundTasks,
    services: ServicesDependency,
) -> Response:
    """Always accept a syntactically valid request with the same response."""
    if services.password_recovery is None:
        raise ApplicationError(ProblemCode.UNAVAILABLE, "Password recovery is not configured")
    address = request.client.host if request.client is not None else "unknown"
    background_tasks.add_task(services.password_recovery.request, body.email, address)
    return Response(status_code=202)


@router.post(
    "/password-resets/confirm",
    operation_id="confirmPasswordReset",
    status_code=204,
    responses=problems(413, 422, 503),
)
def confirm_password_reset(
    body: PasswordResetConfirmationBody, services: ServicesDependency
) -> None:
    """Replace a password with a single-use token."""
    if services.password_recovery is None:
        raise ApplicationError(ProblemCode.UNAVAILABLE, "Password recovery is not configured")
    services.password_recovery.confirm(body.token, body.new_password)


@router.post(
    "/users",
    operation_id="createUser",
    status_code=201,
    responses=problems(403, 409, 413, 422),
)
def create_user(body: SignUpBody, services: ServicesDependency) -> UserBody:
    """Create an account."""
    user = services.accounts.sign_up(body.username, body.email, body.password)
    return UserBody.from_domain(user)


@router.get("/users/me", operation_id="getCurrentUser", responses=problems(401))
def get_current_user(
    session: SessionDependency, services: ServicesDependency
) -> UserBody:
    """Show the signed-in account."""
    return UserBody.from_domain(services.accounts.get_user(session.user_id))


@router.put(
    "/users/me/password",
    operation_id="changePassword",
    status_code=204,
    responses=problems(401, 413, 422, 429),
)
def change_password(
    body: PasswordChangeBody, session: SessionDependency, services: ServicesDependency
) -> None:
    """Change the password and end the other sessions."""
    services.accounts.change_password(session, body.current_password, body.new_password)


@router.post(
    "/users/me/delete",
    operation_id="deleteCurrentUser",
    status_code=204,
    responses=problems(401, 409, 413, 422, 429),
)
def delete_current_user(
    body: AccountDeletionBody,
    response: Response,
    session: SessionDependency,
    services: ServicesDependency,
) -> None:
    """Delete the signed-in account and all it owns."""
    services.accounts.delete(session.user_id, body.password)
    services.session_cookie.clear(response)


@router.post(
    "/sessions",
    operation_id="createSession",
    status_code=201,
    responses=problems(401, 413, 422, 429),
)
def create_session(
    body: LoginBody,
    response: Response,
    services: ServicesDependency,
    session_transport: Annotated[SessionTransport, Header()] = SessionTransport.BEARER,
) -> SessionBody:
    """Sign in."""
    token, session = services.accounts.sign_in(
        body.username, body.password, remember_me=body.remember_me
    )
    if session_transport is SessionTransport.COOKIE:
        services.session_cookie.write(response, token, session)
        return SessionBody(token=None, expires_at=session.expires_at)
    return SessionBody(token=token, expires_at=session.expires_at)


@router.delete(
    "/sessions",
    operation_id="deleteAllSessions",
    status_code=204,
    responses=problems(401),
)
def delete_all_sessions(
    response: Response, session: SessionDependency, services: ServicesDependency
) -> None:
    """Sign out everywhere."""
    services.accounts.sign_out_everywhere(session.user_id)
    services.session_cookie.clear(response)


@router.delete(
    "/sessions/current",
    operation_id="deleteCurrentSession",
    status_code=204,
    responses=problems(401),
)
def delete_current_session(
    response: Response, session: SessionDependency, services: ServicesDependency
) -> None:
    """Sign out."""
    services.accounts.sign_out(session)
    services.session_cookie.clear(response)
