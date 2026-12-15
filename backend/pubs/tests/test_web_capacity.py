"""A crawler on the web pages cannot take the database connections the app's API needs.

On 24 November 2026 PerplexityBot walked the pub and city pages, every connection of the shared
pool went to them, and the app's requests failed after waiting 10 s for one (HTTP 500).
"""

from __future__ import annotations

import asyncio
import itertools
import threading

import pytest
from asgiref.sync import ThreadSensitiveContext
from django.test import AsyncClient

from pubs.web import capacity, pubs_data
from pubs.web.assets import asset_url, stylesheet_name

CRAWLER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
DESKTOPS = ("Windows NT 10.0; Win64; x64", "Macintosh; Intel Mac OS X 10_15_7", "X11; CrOS x86_64 14541.0.0")


def _chrome(desktop: str, version: int) -> str:
    return f"Mozilla/5.0 ({desktop}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{version}.0.{6000 + version}.{version} Safari/537.36"


async def _get(path: str, user_agent: str = "", cookie: bool = False):
    client = AsyncClient()
    if cookie:
        client.cookies["csrftoken"] = "from-the-sign-in-form"
    async with ThreadSensitiveContext():
        return await client.get(path, headers={"User-Agent": user_agent})


@pytest.fixture
def one_place(settings):
    settings.WEB_PAGE_CONCURRENCY = 1
    settings.WEB_PAGE_QUEUE_SECONDS = 0.05


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("/hospody/praha", "Je tu teď narváno"),
        ("/en/pub/u-kocoura-u2fkbfqw", "packed in here"),
        ("/admin/", "Je tu teď narváno"),
    ],
)
async def test_a_web_page_past_the_last_place_gets_a_503_without_the_database(one_place, path, text):
    # No django_db mark: reading the database from any thread would turn the answer into a 500.
    places = capacity._places_of_this_loop()
    await places.acquire()
    try:
        response = await _get(path)
    finally:
        places.release()

    assert response.status_code == 503
    assert response["Retry-After"] == "30"
    assert response["Cache-Control"] == "no-store"
    assert text in response.content.decode()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "path",
    [
        "/v1/pubs/near?lat=50.08&lng=14.43&radius_km=1",
        "/robots.txt",
        "/llms.txt",
        "/.well-known/assetlinks.json",
        asset_url(stylesheet_name(("pubs.css",))),
        "/favicon.ico",
    ],
)
async def test_the_api_and_files_answer_while_every_web_place_is_taken(one_place, path):
    places = capacity._places_of_this_loop()
    await places.acquire()
    try:
        response = await _get(path)
    finally:
        places.release()

    assert response.status_code == 200


@pytest.mark.parametrize("path", ["/web/old.css", "/static/admin/css/old.css"])
async def test_a_missing_file_answers_404_without_the_database_while_every_web_place_is_taken(one_place, path):
    places = capacity._places_of_this_loop()
    await places.acquire()
    try:
        response = await _get(path)
    finally:
        places.release()

    assert response.status_code == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("module", "name"), [(pubs_data, "cities_by_size"), (capacity, "_return_connections")], ids=["view", "returning"]
)
async def test_a_client_that_hangs_up_keeps_its_place_until_its_connection_is_back(one_place, monkeypatch, module, name):
    reached, finish = threading.Event(), threading.Event()
    original = getattr(module, name)

    def slow():
        reached.set()
        finish.wait(5)
        return original()

    monkeypatch.setattr(module, name, slow)
    gone = asyncio.ensure_future(_get("/hospody"))
    assert await asyncio.to_thread(reached.wait, 5)
    gone.cancel()

    # The request's thread still holds its connection, so the place is not free yet.
    assert (await _get("/hospody")).status_code == 503

    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await gone
    assert (await _get("/hospody")).status_code == 200


@pytest.mark.django_db(transaction=True)
async def test_one_user_agent_past_its_share_gets_a_429_and_everyone_else_still_gets_in(settings, monkeypatch):
    settings.WEB_PAGE_CONCURRENCY = 2
    settings.WEB_PAGE_SOURCE_CONCURRENCY = 1
    settings.WEB_PAGE_QUEUE_SECONDS = 1
    reached, finish = threading.Event(), threading.Event()
    original = pubs_data.cities_by_size

    def slow():
        if not reached.is_set():
            reached.set()
            finish.wait(5)
        return original()

    monkeypatch.setattr(pubs_data, "cities_by_size", slow)
    crawling = asyncio.ensure_future(_get("/hospody", CRAWLER))
    assert await asyncio.to_thread(reached.wait, 5)

    waiting = asyncio.ensure_future(_get("/hospoda/u-kocoura-u2fkbfqw", CRAWLER))
    await asyncio.sleep(0.05)
    visitor = await _get("/hospody", PHONE)
    assert not waiting.done()
    more = await waiting
    finish.set()

    assert (await crawling).status_code == 200
    assert more.status_code == 429
    assert more["Retry-After"] == "30" and more["Cache-Control"] == "no-store"
    assert "Je tu teď narváno" in more.content.decode()
    assert visitor.status_code == 200
    assert capacity._this_worker().sources == {}


@pytest.mark.django_db(transaction=True)
async def test_a_burst_of_desktop_chrome_gets_its_429_at_once_and_everyone_else_still_gets_in(settings, monkeypatch):
    # One place per browser: SQLite locks a table when two pages of the test write at once.
    settings.WEB_PAGE_CONCURRENCY = 5
    settings.WEB_PAGE_SOURCE_CONCURRENCY = 1
    settings.WEB_PAGE_QUEUE_SECONDS = 30
    running_and_waiting = 1 + 1
    finish, calls = threading.Event(), itertools.count()
    original = pubs_data.cities_by_size

    def slow():
        if next(calls) < 1:
            finish.wait(30)
        return original()

    monkeypatch.setattr(pubs_data, "cities_by_size", slow)
    burst = [
        asyncio.ensure_future(_get("/hospody", _chrome(desktop, 128 + version)))
        for version in range(4)
        for desktop in DESKTOPS
    ]
    try:
        async with asyncio.timeout(20):
            while sum(request.done() for request in burst) < len(burst) - running_and_waiting:
                await asyncio.sleep(0.01)
        answered = [request.result() for request in burst if request.done()]
        phone = await _get("/hospody", PHONE)
        returning = await _get("/hospody", _chrome(DESKTOPS[0], 131), cookie=True)
        signing_in = await _get("/prihlaseni", _chrome(DESKTOPS[0], 131))
    finally:
        finish.set()
    served = [await request for request in burst]

    assert len(answered) == len(burst) - running_and_waiting
    assert {response.status_code for response in answered} == {429}
    assert {response["Retry-After"] for response in answered} == {"30"}
    assert phone.status_code == 200
    assert returning.status_code == 200
    assert signing_in.status_code == 200
    assert sorted(response.status_code for response in served) == [200] * running_and_waiting + [429] * len(answered)
    assert capacity._this_worker().sources == {}
