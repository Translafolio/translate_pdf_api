"""Routes for accounts and sessions."""

from fastapi import APIRouter

from ..authenticated_route import AuthenticatedRoute
from ..problems import problems
from ..schemas.account import (
    AccountDeletionBody,
    LoginBody,
    SessionBody,
    SignUpBody,
    UserBody,
)
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Account"], route_class=AuthenticatedRoute)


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


@router.post(
    "/users/me/delete",
    operation_id="deleteCurrentUser",
    status_code=204,
    responses=problems(401, 409, 413, 422, 429),
)
def delete_current_user(
    body: AccountDeletionBody, session: SessionDependency, services: ServicesDependency
) -> None:
    """Delete the signed-in account and all it owns."""
    services.accounts.delete(session.user_id, body.password)


@router.post(
    "/sessions",
    operation_id="createSession",
    status_code=201,
    responses=problems(401, 413, 422, 429),
)
def create_session(body: LoginBody, services: ServicesDependency) -> SessionBody:
    """Sign in."""
    token, session = services.accounts.sign_in(
        body.username, body.password, remember_me=body.remember_me
    )
    return SessionBody(token=token, expires_at=session.expires_at)


@router.delete(
    "/sessions/current",
    operation_id="deleteCurrentSession",
    status_code=204,
    responses=problems(401),
)
def delete_current_session(
    session: SessionDependency, services: ServicesDependency
) -> None:
    """Sign out."""
    services.accounts.sign_out(session)
