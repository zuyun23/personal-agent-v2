"""Apps too old to be talked to. They cannot be mended from here, so they are told to update
themselves, and the way to do that always stays open to them."""

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# Raise it to the first version that can follow, when an endpoint changes in a way that older
# ones cannot. Versions count the minutes since 1970: see android/release.sh.
OLDEST = 1
STAYS_OPEN = ("/api/health", "/api/phone/")


class TooOld:
    """Plain ASGI, so that event streams pass through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not scope["path"].startswith(STAYS_OPEN):
            version = Headers(scope=scope).get("x-phone-version", "")
            if version.isdecimal() and int(version[:12]) < OLDEST:
                answer = JSONResponse({"detail": "这个版本太旧了，请先更新"}, 426)
                await answer(scope, receive, send)
                return
        await self._app(scope, receive, send)
