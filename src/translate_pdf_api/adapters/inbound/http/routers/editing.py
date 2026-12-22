"""Routes for the text blocks of a run, their edits and rendering them again."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path

from ..authenticated_route import AuthenticatedRoute
from ..problems import problems
from ..schemas.block import BlockEditBody, RenderBody, TextBlockBody
from ..schemas.run import RunBody
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Editing"], route_class=AuthenticatedRoute)

_MAX_PAGE = 1500

type PageNumber = Annotated[int, Path(ge=1, le=_MAX_PAGE)]


@router.get(
    "/runs/{run_id}/pages/{page}/blocks",
    operation_id="listPageBlocks",
    responses=problems(401, 404, 409),
)
def list_page_blocks(
    run_id: UUID,
    page: PageNumber,
    session: SessionDependency,
    services: ServicesDependency,
) -> list[TextBlockBody]:
    """List the text blocks of a page, in reading order."""
    blocks = services.editing.page_blocks(session.user_id, run_id, page)
    return [TextBlockBody.from_domain(block) for block in blocks]


@router.put(
    "/runs/{run_id}/pages/{page}/blocks/{block_id}/edit",
    operation_id="saveBlockEdit",
    responses=problems(401, 404, 409, 413, 422),
)
def save_block_edit(
    run_id: UUID,
    page: PageNumber,
    block_id: UUID,
    body: BlockEditBody,
    session: SessionDependency,
    services: ServicesDependency,
) -> TextBlockBody:
    """Replace the translation of a block."""
    block = services.editing.save(
        session.user_id, run_id, page, block_id, body.translated_text
    )
    return TextBlockBody.from_domain(block)


@router.delete(
    "/runs/{run_id}/pages/{page}/blocks/{block_id}/edit",
    operation_id="deleteBlockEdit",
    responses=problems(401, 404, 409),
)
def delete_block_edit(
    run_id: UUID,
    page: PageNumber,
    block_id: UUID,
    session: SessionDependency,
    services: ServicesDependency,
) -> TextBlockBody:
    """Go back to the machine translation of a block."""
    block = services.editing.revert(session.user_id, run_id, page, block_id)
    return TextBlockBody.from_domain(block)


@router.post(
    "/runs/{run_id}/render",
    operation_id="renderRun",
    status_code=202,
    responses=problems(401, 404, 409, 413, 422),
)
def render_run(
    run_id: UUID,
    body: RenderBody,
    session: SessionDependency,
    services: ServicesDependency,
) -> RunBody:
    """Render pages again with the run's edits."""
    run = services.editing.render(session.user_id, run_id, body.to_domain())
    return RunBody.from_domain(run)
