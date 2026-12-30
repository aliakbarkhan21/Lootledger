"""The server stops itself once the last tab is gone, and never sooner.

The grace period is shortened here so the suite stays quick; the real value
is checked on its own."""
from __future__ import annotations

import asyncio

import pytest
from starlette.websockets import WebSocketDisconnect

from api import lifecycle
from api.lifecycle import TabWatch

GRACE = 0.1


def _run(scenario):
    """Run a scenario against a live watch; returns how often it asked to stop."""
    async def go():
        stops = []
        watch = TabWatch(grace=GRACE, lost_grace=GRACE * 5)
        watch.enable(lambda: stops.append(1))
        await scenario(watch, stops)
        return len(stops)
    return asyncio.run(go())


def test_the_grace_period_is_ten_seconds():
    assert lifecycle.watch.grace == 10
    assert lifecycle.watch.lost_grace == 600


def test_stops_after_the_last_tab_closes():
    async def scenario(watch, stops):
        watch.tab_opened()
        watch.tab_closed()
        await asyncio.sleep(GRACE / 2)
        assert stops == []
        await asyncio.sleep(GRACE)
    assert _run(scenario) == 1


def test_a_refresh_cancels_the_shutdown():
    async def scenario(watch, _stops):
        watch.tab_opened()
        watch.tab_closed()
        await asyncio.sleep(GRACE / 2)
        watch.tab_opened()
        await asyncio.sleep(GRACE * 2)
    assert _run(scenario) == 0


def test_closing_one_of_two_tabs_keeps_it_running():
    async def scenario(watch, _stops):
        watch.tab_opened()
        watch.tab_opened()
        watch.tab_closed()
        await asyncio.sleep(GRACE * 2)
    assert _run(scenario) == 0


def test_waits_for_a_running_request_then_stops():
    async def scenario(watch, stops):
        watch.tab_opened()
        watch.request_started()
        watch.tab_closed()
        await asyncio.sleep(GRACE * 2)
        assert stops == []
        watch.request_finished()
        await asyncio.sleep(GRACE * 2)
    assert _run(scenario) == 1


def test_a_page_load_during_the_countdown_gets_the_full_grace_again():
    # The launcher checks /api/health, then opens a tab. The server must not
    # go away between the two.
    async def scenario(watch, stops):
        watch.tab_opened()
        watch.tab_closed()
        await asyncio.sleep(GRACE * 0.7)
        watch.request_started()
        watch.request_finished()
        await asyncio.sleep(GRACE * 0.7)
        assert stops == []
        await asyncio.sleep(GRACE)
    assert _run(scenario) == 1


def test_does_not_stop_before_any_tab_has_opened():
    async def scenario(watch, _stops):
        watch.request_started()
        watch.request_finished()
        await asyncio.sleep(GRACE * 2)
    assert _run(scenario) == 0


def test_a_tab_the_browser_unloaded_gets_the_long_grace():
    # Memory Saver drops a background tab's connection without a goodbye.
    async def scenario(watch, stops):
        watch.tab_opened()
        watch.tab_closed(lost=True)
        await asyncio.sleep(GRACE * 3)
        assert stops == []
        await asyncio.sleep(GRACE * 4)
    assert _run(scenario) == 1


def test_closing_another_tab_does_not_shorten_an_unloaded_tabs_grace():
    async def scenario(watch, stops):
        watch.tab_opened()
        watch.tab_opened()
        watch.tab_closed(lost=True)
        watch.tab_closed()
        await asyncio.sleep(GRACE * 3)
        assert stops == []
    assert _run(scenario) == 0


def test_an_unloaded_tab_that_comes_back_closes_normally():
    async def scenario(watch, _stops):
        watch.tab_opened()
        watch.tab_closed(lost=True)
        watch.tab_opened()
        watch.tab_closed()
        await asyncio.sleep(GRACE * 2)
    assert _run(scenario) == 1


def test_never_stops_unless_enabled():
    async def go():
        watch = TabWatch(grace=0)
        watch.tab_opened()
        watch.tab_closed()
        await asyncio.sleep(0.05)
    asyncio.run(go())


def test_the_page_socket_counts_as_a_tab(client):
    assert lifecycle.watch.tabs == 0
    with client.websocket_connect("/api/tab", headers={"origin": "http://testserver"}):
        client.get("/api/health")
        assert lifecycle.watch.tabs == 1
    client.get("/api/health")
    assert lifecycle.watch.tabs == 0


@pytest.mark.parametrize("code, lost", [(lifecycle.GOODBYE, False), (1001, True), (1006, True)])
def test_only_a_goodbye_counts_as_closing_the_tab(client, monkeypatch, code, lost):
    seen = []
    real = lifecycle.watch.tab_closed
    monkeypatch.setattr(lifecycle.watch, "tab_closed",
                        lambda lost=False: (seen.append(lost), real(lost)))
    with client.websocket_connect("/api/tab", headers={"origin": "http://testserver"}) as ws:
        ws.close(code)
    client.get("/api/health")
    assert seen == [lost]


def test_another_site_cannot_hold_the_server_open(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/tab", headers={"origin": "http://evil.example"}):
            pass
    assert lifecycle.watch.tabs == 0


def test_requests_are_counted_while_they_run(client, monkeypatch):
    seen = []
    real = lifecycle.watch.request_finished
    monkeypatch.setattr(lifecycle.watch, "request_finished",
                        lambda: (seen.append(lifecycle.watch.requests), real()))
    client.get("/api/health")
    assert seen == [1]
    assert lifecycle.watch.requests == 0
