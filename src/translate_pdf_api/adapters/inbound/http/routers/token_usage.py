"""Routes for token usage."""

from typing import Annotated

from fastapi import APIRouter, Query

from ..authenticated_route import AuthenticatedRoute
from ..problems import problems
from ..schemas.token_usage import TokenUsageBody
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Account"], route_class=AuthenticatedRoute)


@router.get(
    "/users/me/token-usage",
    operation_id="getTokenUsage",
    responses=problems(401, 422),
)
def get_token_usage(
    session: SessionDependency,
    services: ServicesDependency,
    days: Annotated[int, Query(ge=1, le=366)] = 30,
) -> list[TokenUsageBody]:
    """Add up the tokens that the user's runs used."""
    usage = services.token_usage.recent(session.user_id, days)
    return [TokenUsageBody.from_domain(item) for item in usage]
