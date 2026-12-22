"""Routes for folders."""

from uuid import UUID

from fastapi import APIRouter

from ..authenticated_route import AuthenticatedRoute
from ..problems import problems
from ..schemas.folder import FolderBody, FolderInputBody
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["Folders"], route_class=AuthenticatedRoute)


@router.get("/folders", operation_id="listFolders", responses=problems(401))
def list_folders(
    session: SessionDependency, services: ServicesDependency
) -> list[FolderBody]:
    """List the user's folders, by name."""
    folders = services.folders.list_folders(session.user_id)
    return [FolderBody.from_domain(folder) for folder in folders]


@router.post(
    "/folders",
    operation_id="createFolder",
    status_code=201,
    responses=problems(401, 409, 413, 422),
)
def create_folder(
    body: FolderInputBody, session: SessionDependency, services: ServicesDependency
) -> FolderBody:
    """Create a folder."""
    return FolderBody.from_domain(services.folders.create(session.user_id, body.name))


@router.put(
    "/folders/{folder_id}",
    operation_id="renameFolder",
    responses=problems(401, 404, 409, 413, 422),
)
def rename_folder(
    folder_id: UUID,
    body: FolderInputBody,
    session: SessionDependency,
    services: ServicesDependency,
) -> FolderBody:
    """Rename a folder."""
    return FolderBody.from_domain(
        services.folders.rename(session.user_id, folder_id, body.name)
    )


@router.delete(
    "/folders/{folder_id}",
    operation_id="deleteFolder",
    status_code=204,
    responses=problems(401, 404),
)
def delete_folder(
    folder_id: UUID, session: SessionDependency, services: ServicesDependency
) -> None:
    """Delete a folder. Its files stay."""
    services.folders.delete(session.user_id, folder_id)
