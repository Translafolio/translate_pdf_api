"""A route that checks the token before it judges the request."""

from collections.abc import Callable, Coroutine

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from .services import authenticate_request, get_session


class AuthenticatedRoute(APIRoute):
    """Answers 401, not 422, to a request without a token on a secured route.

    FastAPI parses the body before it runs the dependencies, so a body that is not
    JSON would otherwise be reported to someone who has not signed in.
    """

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[object, object, Response]]:
        """Wrap FastAPI's handler."""
        handle = super().get_route_handler()
        secured = any(item.call is get_session for item in self.dependant.dependencies)

        async def authenticate_first(request: Request) -> Response:
            try:
                return await handle(request)
            except RequestValidationError:
                if secured:
                    await authenticate_request(request)
                raise

        return authenticate_first
