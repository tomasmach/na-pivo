"""How many web requests one worker serves at once, so the app's API always has database connections left.

The web and the API share each worker's pool of database connections, and nothing limited how many
requests a worker takes on at once. A crawler walking thousands of pub pages used every connection,
and the app's requests waited ``DB_POOL_TIMEOUT`` for one and failed with a 500. A web request now
first waits for one of ``WEB_PAGE_CONCURRENCY`` places, before anything that reads the database.

Requests with one User-Agent hold at most ``WEB_PAGE_SOURCE_CONCURRENCY`` of those places. On 13 December
2026 one crawler sent hundreds of pub pages at once from as many addresses, and everyone waiting
behind it got a 503. Now its own requests wait for its share and the other places stay free.

Past ``WEB_PAGE_QUEUE_SECONDS`` a request gets Retry-After, which crawlers read as "come back later":
a 429 when its User-Agent holds all of its share, a 503 when the worker is full.
"""

from __future__ import annotations

import asyncio
import threading
import time
import weakref
from dataclasses import dataclass, field

from asgiref.sync import iscoroutinefunction, sync_to_async
from django.conf import settings
from django.db import connections
from django.http import HttpRequest, HttpResponse
from django.urls import Resolver404, resolve
from django.utils import translation
from django.utils.decorators import sync_and_async_middleware
from django.utils.translation import gettext

from pubs.web.assets import web_asset
from pubs.web.pages import _path_lang, render_page
from pubs.web_views import (
    android_asset_statements,
    apple_app_site_association,
    invite_asset,
    llms_txt,
    robots_txt,
)

RETRY_AFTER_SECONDS = 30
# Files that never read the database. The 503 page needs its stylesheet, and robots and phones read
# robots.txt and /.well-known/ about the whole site: a 503 on robots.txt stops Google crawling for hours.
_FILES = frozenset(
    {web_asset, invite_asset, robots_txt, llms_txt, apple_app_site_association, android_asset_statements}
)


@dataclass
class _Worker:
    places: asyncio.Semaphore
    sources: dict[str, _Source] = field(default_factory=dict)


@dataclass
class _Source:
    places: asyncio.Semaphore | threading.Semaphore
    requests: int = 0


_workers: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _Worker] = weakref.WeakKeyDictionary()


def _limited(request: HttpRequest) -> bool:
    if request.path_info.startswith("/v1/"):
        return False
    try:
        return resolve(request.path_info).func not in _FILES
    except Resolver404:
        return True


def _source_key(request: HttpRequest) -> str:
    return request.headers.get("User-Agent", "")


def _busy(request: HttpRequest, status: int = 503) -> HttpResponse:
    with translation.override(_path_lang(request)):
        response = render_page(request, "web/busy.html", title=gettext("Zkus to prosím za chvíli"), status=status)
    response["Retry-After"] = str(RETRY_AFTER_SECONDS)
    response["Cache-Control"] = "no-store"
    return response


def _this_worker() -> _Worker:
    loop = asyncio.get_running_loop()
    if loop not in _workers:
        _workers[loop] = _Worker(asyncio.Semaphore(settings.WEB_PAGE_CONCURRENCY))
    return _workers[loop]


def _places_of_this_loop() -> asyncio.Semaphore:
    return _this_worker().places


def _return_connections() -> None:
    """Hand the request's connection back to the pool now, not once the body has gone out to the client."""

    for connection in connections.all(initialized_only=True):
        if not connection.in_atomic_block:
            connection.close_if_unusable_or_obsolete()


async def _take(place: asyncio.Semaphore, deadline: float) -> bool:
    try:
        async with asyncio.timeout_at(deadline):
            await place.acquire()
    except TimeoutError:
        return False
    return True


@sync_and_async_middleware
def web_capacity_middleware(get_response):
    if iscoroutinefunction(get_response):

        async def middleware(request: HttpRequest) -> HttpResponse:
            if not _limited(request):
                return await get_response(request)
            worker, key = _this_worker(), _source_key(request)
            source = worker.sources.get(key)
            if source is None:
                source = worker.sources[key] = _Source(asyncio.Semaphore(settings.WEB_PAGE_SOURCE_CONCURRENCY))
            source.requests += 1
            held: list[asyncio.Semaphore] = []

            def leave(_done: object = None) -> None:
                for place in held:
                    place.release()
                source.requests -= 1
                if not source.requests:
                    del worker.sources[key]

            deadline = asyncio.get_running_loop().time() + settings.WEB_PAGE_QUEUE_SECONDS
            try:
                if not await _take(source.places, deadline):
                    leave()
                    return _busy(request, 429)
                held.append(source.places)
                if not await _take(worker.places, deadline):
                    leave()
                    return _busy(request)
                held.append(worker.places)
            except asyncio.CancelledError:
                leave()
                raise
            try:
                return await get_response(request)
            finally:
                connections_back = asyncio.ensure_future(sync_to_async(_return_connections)())
                connections_back.add_done_callback(leave)
                await asyncio.shield(connections_back)

    else:
        places = threading.BoundedSemaphore(settings.WEB_PAGE_CONCURRENCY)
        sources: dict[str, _Source] = {}
        lock = threading.Lock()

        def middleware(request: HttpRequest) -> HttpResponse:
            if not _limited(request):
                return get_response(request)
            key = _source_key(request)
            with lock:
                source = sources.get(key)
                if source is None:
                    source = sources[key] = _Source(threading.Semaphore(settings.WEB_PAGE_SOURCE_CONCURRENCY))
                source.requests += 1
            deadline = time.monotonic() + settings.WEB_PAGE_QUEUE_SECONDS
            try:
                if not source.places.acquire(timeout=settings.WEB_PAGE_QUEUE_SECONDS):
                    return _busy(request, 429)
                try:
                    if not places.acquire(timeout=max(0.0, deadline - time.monotonic())):
                        return _busy(request)
                    try:
                        return get_response(request)
                    finally:
                        places.release()
                finally:
                    source.places.release()
            finally:
                with lock:
                    source.requests -= 1
                    if not source.requests:
                        del sources[key]

    return middleware
