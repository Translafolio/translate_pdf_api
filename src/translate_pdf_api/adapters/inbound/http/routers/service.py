"""Routes that need no account."""

from fastapi import APIRouter

from .....domain.errors import ApplicationError, ProblemCode
from ..problems import problems
from ..schemas.glossary import LanguageBody
from ..schemas.service import HealthBody
from ..services import ServicesDependency

router = APIRouter(tags=["Service"])


@router.get("/languages", operation_id="listLanguages")
def list_languages(services: ServicesDependency) -> list[LanguageBody]:
    """List the supported languages."""
    return [
        LanguageBody(code=language.code, name=language.name)
        for language in services.glossary.languages()
    ]


@router.get("/health", operation_id="getHealth", responses=problems(503))
def get_health(services: ServicesDependency) -> HealthBody:
    """Check that the API and its database work."""
    if not services.is_healthy():
        raise ApplicationError(ProblemCode.UNAVAILABLE, "The database is unavailable")
    return HealthBody(status="ok")
