"""Routes for LLM credentials and settings."""

from uuid import UUID

from fastapi import APIRouter

from .....domain.llm import LlmProvider
from ..authenticated_route import AuthenticatedRoute
from ..problems import problems
from ..schemas.llm import (
    ConnectionResultBody,
    CredentialBody,
    CredentialInputBody,
    KnownModelBody,
    SettingsBody,
)
from ..services import ServicesDependency, SessionDependency

router = APIRouter(tags=["LLM"], route_class=AuthenticatedRoute)


@router.get(
    "/llm-credentials", operation_id="listLlmCredentials", responses=problems(401)
)
def list_credentials(
    session: SessionDependency, services: ServicesDependency
) -> list[CredentialBody]:
    """List the user's credentials, without their keys."""
    return [
        CredentialBody.from_domain(credential)
        for credential in services.llm.list_credentials(session.user_id)
    ]


@router.post(
    "/llm-credentials",
    operation_id="createLlmCredential",
    status_code=201,
    responses=problems(401, 409, 413, 422),
)
def create_credential(
    body: CredentialInputBody, session: SessionDependency, services: ServicesDependency
) -> CredentialBody:
    """Store a credential."""
    credential = services.llm.create_credential(session.user_id, body.to_domain())
    return CredentialBody.from_domain(credential)


@router.post(
    "/llm-credentials/test",
    operation_id="testLlmConnection",
    responses=problems(401, 404, 413, 422),
)
def test_connection(
    body: CredentialInputBody,
    session: SessionDependency,
    services: ServicesDependency,
    credential_id: UUID | None = None,
) -> ConnectionResultBody:
    """Check a draft without saving it."""
    models = services.llm.test_connection(
        session.user_id, body.to_domain(), credential_id
    )
    return ConnectionResultBody(connected=models is not None, models=models or [])


@router.put(
    "/llm-credentials/{credential_id}",
    operation_id="replaceLlmCredential",
    responses=problems(401, 404, 409, 413, 422),
)
def replace_credential(
    credential_id: UUID,
    body: CredentialInputBody,
    session: SessionDependency,
    services: ServicesDependency,
) -> CredentialBody:
    """Replace a credential."""
    credential = services.llm.replace_credential(
        session.user_id, credential_id, body.to_domain()
    )
    return CredentialBody.from_domain(credential)


@router.delete(
    "/llm-credentials/{credential_id}",
    operation_id="deleteLlmCredential",
    status_code=204,
    responses=problems(401, 404, 409),
)
def delete_credential(
    credential_id: UUID, session: SessionDependency, services: ServicesDependency
) -> None:
    """Delete a credential."""
    services.llm.delete_credential(session.user_id, credential_id)


@router.get(
    "/llm-settings", operation_id="getLlmSettings", responses=problems(401, 404)
)
def get_settings(
    session: SessionDependency, services: ServicesDependency
) -> SettingsBody:
    """Show which model each step uses."""
    return SettingsBody.from_domain(services.llm.get_settings(session.user_id))


@router.put(
    "/llm-settings",
    operation_id="replaceLlmSettings",
    responses=problems(401, 413, 422),
)
def replace_settings(
    body: SettingsBody, session: SessionDependency, services: ServicesDependency
) -> SettingsBody:
    """Choose the model of each step."""
    settings = services.llm.replace_settings(session.user_id, body.to_domain())
    return SettingsBody.from_domain(settings)


@router.get("/llm-models", operation_id="listLlmModels", responses=problems(401, 422))
def list_models(
    provider: LlmProvider, _: SessionDependency, services: ServicesDependency
) -> list[KnownModelBody]:
    """List the chat models known for a provider."""
    return [
        KnownModelBody.from_domain(model)
        for model in services.llm.known_models(provider)
    ]
