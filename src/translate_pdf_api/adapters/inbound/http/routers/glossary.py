"""Routes for series and glossary terms."""

from typing import Annotated

from fastapi import APIRouter, Query

from ..authenticated_route import AuthenticatedRoute
from ..paging import DEFAULT_LIMIT, Limit, Offset, split_offset_page
from ..problems import problems
from ..schemas.base import NO_CONTROL_CHARACTERS
from ..schemas.glossary import (
    GlossaryTermBody,
    GlossaryTermPageBody,
    SavedGlossaryTermBody,
    SavedSeriesBody,
    SeriesBody,
    SeriesPageBody,
)
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Glossary"], route_class=AuthenticatedRoute)

type _Text = Annotated[str, NO_CONTROL_CHARACTERS]
type _Search = Annotated[_Text | None, Query(min_length=1, max_length=255)]


@router.get("/series", operation_id="listSeries", responses=problems(401, 422))
def list_series(
    _: SessionDependency,
    services: ServicesDependency,
    q: _Search = None,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> SeriesPageBody:
    """List the series that anyone registered, by title."""
    found = services.glossary.list_series(q, limit + 1, offset)
    page, next_offset = split_offset_page(found, limit, offset)
    return SeriesPageBody(
        items=[SavedSeriesBody.from_domain(series) for series in page],
        next_offset=next_offset,
    )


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


@router.get(
    "/glossary-terms",
    operation_id="listGlossaryTerms",
    responses=problems(401, 404, 422),
)
def list_glossary_terms(
    _: SessionDependency,
    services: ServicesDependency,
    series: Annotated[_Text, Query(min_length=1, max_length=255)],
    q: _Search = None,
    limit: Limit = DEFAULT_LIMIT,
    offset: Offset = 0,
) -> GlossaryTermPageBody:
    """List the terms that anyone saved for a series, by term."""
    found = services.glossary.list_terms(series, q, limit + 1, offset)
    page, next_offset = split_offset_page(found, limit, offset)
    return GlossaryTermPageBody(
        items=[SavedGlossaryTermBody.from_domain(term) for term in page],
        next_offset=next_offset,
    )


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
