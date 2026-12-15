"""How many web requests one worker serves at once, so the app's API always has database connections left.

The web and the API share each worker's pool of database connections, and nothing limited how many
requests a worker takes on at once. A crawler walking thousands of pub pages used every connection,
and the app's requests waited ``DB_POOL_TIMEOUT`` for one and failed with a 500. A web request now
first waits for one of ``WEB_PAGE_CONCURRENCY`` places, before anything that reads the database.

Requests of one browser hold at most ``WEB_PAGE_SOURCE_CONCURRENCY`` of those places, and as many more
wait for them. On 13 and 14 December 2026 a crawler sent hundreds of pub pages at once from as many
addresses, as desktop Chrome on Windows, macOS and ChromeOS. A browser was its whole User-Agent then, so
every version and system had places of its own. They and everyone behind them waited five seconds and
got a 429 or a 503. A browser is now its User-Agent without the version numbers and the desktop system,
and a request past the ones that may wait gets its 429 at once. That crawler asked for public pages,
which set no cookie, so a request with any cookie and a request for a sign-in page count apart from it.

A request that waits ``WEB_PAGE_QUEUE_SECONDS`` gets Retry-After, which crawlers read as "come back
later": a 429 if it was still waiting for a place of its browser, a 503 if it was waiting for a place of
the worker by then.
"""

from __future__ import annotations

import asyncio
import re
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

from pubs.web import auth_views
from pubs.web.assets import admin_asset, web_asset
from pubs.web.pages import _path_lang, not_found, render_page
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
    {web_asset, admin_asset, invite_asset, robots_txt, llms_txt, apple_app_site_association, android_asset_statements}
)
# Google and Apple post back to oauth_return from their own site, which sends no cookie.
_SIGN_IN = frozenset(
    {
        auth_views.login,
        auth_views.register,
        auth_views.forgot_password,
        auth_views.reset_password,
        auth_views.oauth_return,
    }
)
_VERSION = re.compile(r"[\d._]+")
_DESKTOP = re.compile(r"\((?:Windows|Macintosh|X11)[^)]*\)")


@dataclass
class _Worker:
    places: asyncio.Semaphore
    sources: dict[tuple[str, bool], _Source] = field(default_factory=dict)


@dataclass
class _Source:
    places: asyncio.Semaphore | threading.Semaphore
    requests: int = 0


_workers: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _Worker] = weakref.WeakKeyDictionary()


def _queued_view(request: HttpRequest):
    """The view a request waits in the queue for; None for the API and files, which skip it."""

    if request.path_info.startswith("/v1/"):
        return None
    try:
        view = resolve(request.path_info).func
    except Resolver404:
        return not_found
    return None if view in _FILES else view


def _source_key(request: HttpRequest, view) -> tuple[str, bool]:
    browser = _VERSION.sub("", _DESKTOP.sub("", request.headers.get("User-Agent", ""), count=1))
    return browser, view in _SIGN_IN or bool(request.COOKIES)


def _past_the_waiting(source: _Source) -> bool:
    return source.requests > 2 * settings.WEB_PAGE_SOURCE_CONCURRENCY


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
            view = _queued_view(request)
            if view is None:
                return await get_response(request)
            worker, key = _this_worker(), _source_key(request, view)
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

            if _past_the_waiting(source):
                leave()
                return _busy(request, 429)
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
        sources: dict[tuple[str, bool], _Source] = {}
        lock = threading.Lock()

        def middleware(request: HttpRequest) -> HttpResponse:
            view = _queued_view(request)
            if view is None:
                return get_response(request)
            key = _source_key(request, view)
            with lock:
                source = sources.get(key)
                if source is None:
                    source = sources[key] = _Source(threading.Semaphore(settings.WEB_PAGE_SOURCE_CONCURRENCY))
                source.requests += 1
                past_the_waiting = _past_the_waiting(source)
            deadline = time.monotonic() + settings.WEB_PAGE_QUEUE_SECONDS
            try:
                if past_the_waiting or not source.places.acquire(timeout=settings.WEB_PAGE_QUEUE_SECONDS):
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
