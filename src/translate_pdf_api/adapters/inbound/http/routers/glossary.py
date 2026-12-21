"""Routes for series and glossary terms."""

from fastapi import APIRouter

from ..authenticated_route import AuthenticatedRoute
from ..problems import problems
from ..schemas.glossary import GlossaryTermBody, SeriesBody
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Glossary"], route_class=AuthenticatedRoute)


@router.post(
    "/series",
    operation_id="saveSeries",
    status_code=204,
    responses=problems(401, 413, 422),
)
def save_series(
    body: SeriesBody, _: SessionDependency, services: ServicesDependency
) -> None:
    """Register a series, or add titles to one."""
    services.glossary.save_series(body.title, body.aliases)


@router.post(
    "/glossary-terms",
    operation_id="saveGlossaryTerm",
    status_code=204,
    responses=problems(401, 413, 422),
)
def save_glossary_term(
    body: GlossaryTermBody, _: SessionDependency, services: ServicesDependency
) -> None:
    """Save a term and its translations."""
    services.glossary.save_term(body.to_domain())
