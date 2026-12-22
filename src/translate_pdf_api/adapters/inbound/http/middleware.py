"""Rules that apply to every request and response."""

from collections.abc import Collection

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# The largest valid request is far smaller. Only routes that take files have their own
# limit.
_MAX_BODY_BYTES = 256 * 1024


class BodyLimitMiddleware:
    """Stop reading a request once it is too large."""

    def __init__(self, app: ASGIApp, *, unlimited_paths: Collection[str]) -> None:
        self._app = app
        self._unlimited_paths = frozenset(unlimited_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on with a counted body."""
        if scope["type"] != "http" or scope["path"] in self._unlimited_paths:
            await self._app(scope, receive, send)
            return
        received = 0

        async def receive_limited() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > _MAX_BODY_BYTES:
                raise HTTPException(413)
            return message

        await self._app(scope, receive_limited, send)


class SecurityHeadersMiddleware:
    """Keep private answers out of caches, and from being taken for web pages."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Add the headers to the response."""

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
            await send(message)

        await self._app(scope, receive, send_with_headers)


def content_length(headers: Headers) -> int | None:
    """Return the announced size of a body, if it is a number."""
    value = headers.get("content-length", "")
    return int(value) if value.isascii() and value.isdigit() else None
