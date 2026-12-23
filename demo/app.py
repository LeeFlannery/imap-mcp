"""The public demo: imap-mcp over HTTP, a page to try it on, and live checks.

The page calls /mcp from the browser, so the request and response it shows are
the real MCP messages. Nothing here changes how imap-mcp works.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import OrderedDict
from pathlib import Path

import checks
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from imap_mcp import accounts, imap
from imap_mcp.server import mcp

# The SDK logs a line or two for every request.
logging.getLogger("mcp").setLevel(logging.WARNING)

STATIC = Path(__file__).parent / "static"
MAX_BODY = 16 * 1024

# Requests a visitor may make to /mcp and /api: a burst, then a steady rate.
BURST = 30
PER_SECOND = 1.0
MAX_VISITORS = 5000
# Mail requests handled at once, for all visitors together. It holds even if
# someone sends made-up X-Forwarded-For headers to get past the limit above.
MAX_CONCURRENT = 8

HEADERS = {
    b"content-security-policy": b"default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"no-referrer",
}


async def health(request: Request) -> JSONResponse:
    """Healthy only when a login to the mail server works too."""

    def login() -> None:
        with imap.open_box(accounts.get_account("personal")):
            pass

    try:
        await asyncio.wait_for(asyncio.to_thread(login), timeout=4)
    except Exception as e:  # noqa: BLE001 -- any failure means unhealthy
        return JSONResponse({"status": "mail server down", "error": type(e).__name__}, 503)
    return JSONResponse({"status": "ok"})


_checks_lock = asyncio.Lock()


async def run_checks(request: Request) -> JSONResponse:
    async with _checks_lock:  # they share the control mailbox
        return JSONResponse(await checks.run())


class Guard:
    """Adds the security headers and limits how hard one visitor, and all of
    them together, can use the mail server."""

    def __init__(self, app) -> None:
        self.app = app
        self.slots = asyncio.Semaphore(MAX_CONCURRENT)
        self.buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def _allowed(self, visitor: str) -> bool:
        now = time.monotonic()
        tokens, last = self.buckets.pop(visitor, (float(BURST), now))
        tokens = min(BURST, tokens + (now - last) * PER_SECOND)
        self.buckets[visitor] = (max(tokens - 1, 0.0), now)
        while len(self.buckets) > MAX_VISITORS:
            self.buckets.popitem(last=False)
        return tokens >= 1

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *HEADERS.items()]
            await send(message)

        if not scope["path"].startswith(("/mcp", "/api/")):
            await self.app(scope, receive, send_with_headers)
            return
        request = Request(scope)
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        visitor = forwarded or (request.client.host if request.client else "unknown")
        if not self._allowed(visitor):
            busy = JSONResponse(
                {"error": "Too many requests. Wait a few seconds and try again."},
                429,
                headers={"Retry-After": "5"},
            )
            await busy(scope, receive, send_with_headers)
            return
        async with self.slots:
            await self.app(scope, receive, send_with_headers)


def _transport_security() -> TransportSecuritySettings:
    """Accept only the names this service is reached by: the one Render sets,
    any in DEMO_HOSTS (comma-separated, for a custom domain), and localhost."""
    names = [os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")]
    names += os.environ.get("DEMO_HOSTS", "").split(",")
    hosts = [n.strip() for n in names if n.strip()]
    local = ["localhost:*", "127.0.0.1:*"]
    return TransportSecuritySettings(
        allowed_hosts=[*hosts, *local],
        allowed_origins=[*(f"https://{h}" for h in hosts), *(f"http://{h}" for h in local)],
    )


# Stateless, with plain JSON answers: any request can stand alone, so a restart
# never strands a visitor's session.
_app = mcp.streamable_http_app(
    stateless_http=True,
    json_response=True,
    max_request_body_size=MAX_BODY,
    transport_security=_transport_security(),
)
_app.router.routes += [
    Route("/health", health),
    Route("/api/checks", run_checks, methods=["POST"]),
    Mount("/", StaticFiles(directory=STATIC, html=True)),
]
app = Guard(_app)
