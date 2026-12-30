"""Stops the local server once its last browser tab has gone.

Every open page holds one WebSocket to /api/tab, and closes it with GOODBYE as
the tab closes. A tab left in the background sends nothing and needs to send
nothing, so throttled timers cannot make it look closed. It is a
WebSocket rather than an SSE stream because a browser allows about six ordinary
connections per host, and a stream per tab would use them up.

A connection that ends without GOODBYE belongs to a tab the browser unloaded to
save memory, which is still on screen, or to a browser that crashed. Nothing
tells the two apart, so the server waits much longer before it stops.

The server stops when no tab is open, no request is running, and neither has
changed for the grace period. It never stops before a first tab has connected.
Nothing here does anything until start.py calls `watch.enable`, so
`uvicorn api.main:app`, --dev and the tests run on as they always have.
"""
from __future__ import annotations

import asyncio
from typing import Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

GRACE_SECONDS = 10.0
LOST_GRACE_SECONDS = 600.0
GOODBYE = 4001   # frontend/src/lib/tabLink.ts closes with this


class TabWatch:
    """Counts open tabs and running requests. Event-loop thread only."""

    def __init__(self, grace: float = GRACE_SECONDS,
                 lost_grace: float = LOST_GRACE_SECONDS) -> None:
        self.grace = grace
        self.lost_grace = lost_grace
        self.tabs = 0
        self.requests = 0
        self._seen_tab = False
        self._lost_until = 0.0
        self._stop: Callable[[], None] | None = None
        self._timer: asyncio.TimerHandle | None = None

    def enable(self, stop: Callable[[], None]) -> None:
        self._stop = stop

    def tab_opened(self) -> None:
        self.tabs += 1
        self._seen_tab = True
        self._lost_until = 0.0
        self._reset()

    def tab_closed(self, lost: bool = False) -> None:
        self.tabs -= 1
        if lost:
            self._lost_until = asyncio.get_running_loop().time() + self.lost_grace
        self._reset()

    def request_started(self) -> None:
        self.requests += 1
        self._reset()

    def request_finished(self) -> None:
        self.requests -= 1
        self._reset()

    def _reset(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None
        if self._stop and self._seen_tab and not self.tabs and not self.requests:
            loop = asyncio.get_running_loop()
            self._timer = loop.call_at(max(loop.time() + self.grace, self._lost_until), self._stop)


watch = TabWatch()


class CountRequests:
    """Plain ASGI, so a streamed reply counts until its last byte."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        watch.request_started()
        try:
            await self.app(scope, receive, send)
        finally:
            watch.request_finished()


router = APIRouter()


@router.websocket("/api/tab")
async def tab(ws: WebSocket) -> None:
    # Browsers let any site open a socket to localhost; only our own page may
    # keep the server running.
    if urlsplit(ws.headers.get("origin", "")).netloc != ws.headers.get("host"):
        await ws.close()
        return
    await ws.accept()
    watch.tab_opened()
    lost = True
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect as gone:
        lost = gone.code != GOODBYE
    finally:
        watch.tab_closed(lost)
