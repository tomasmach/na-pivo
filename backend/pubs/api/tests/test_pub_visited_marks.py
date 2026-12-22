"""Tests for PUT/GET /v1/pub-visited-marks: what differs from the favourites it shares code with."""

from __future__ import annotations

import uuid

import pytest
from django.core.cache import cache
from django.db import transaction
from rest_framework import status
from rest_framework.test import APIClient

from pubs import accounts
from pubs.enrichment import geohash8
from pubs.models import (
    Account,
    PubFavorite,
    PubVisit,
    PubVisitedMark,
    PubVisitedMarkTombstone,
    XpEvent,
)

_LAT = 50.0876
_LNG = 14.4214
_KEY = geohash8(_LAT, _LNG)
_ITEM = {
    "cache_key": _KEY,
    "name": "U Zlatého tygra",
    "lat": _LAT,
    "lng": _LNG,
    "external_id": "mapy:1",
    "city": "Praha",
    "updated_at": "2026-06-12T17:45:00+00:00",
}


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()
    yield
    cache.clear()


def _register(client: APIClient, device_id: str | None = None) -> dict[str, str]:
    resp = client.post(
        "/v1/account", data={"device_id": device_id or str(uuid.uuid4())}, format="json"
    )
    assert resp.status_code == status.HTTP_201_CREATED
    return {"HTTP_AUTHORIZATION": f"Bearer {resp.json()['token']}"}


def _put(client, auth, **overrides):
    data = {
        "name": "U Zlatého tygra",
        "lat": _LAT,
        "lng": _LNG,
        "city": "Praha",
        "external_id": "mapy:1",
        "visited": True,
        "updated_at": "2026-06-12T19:45:00+02:00",
        **overrides,
    }
    return client.put("/v1/pub-visited-marks", data=data, format="json", **auth)


@pytest.mark.django_db
def test_requires_account_token(client):
    assert client.get("/v1/pub-visited-marks").status_code == status.HTTP_401_UNAUTHORIZED
    assert _put(client, {}).status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_tick_keeps_the_city_and_stays_private(client):
    auth = _register(client)
    assert _put(client, auth).json() == {**_ITEM, "applied": True}

    assert client.get("/v1/pub-visited-marks", **auth).json() == {"visited": [_ITEM], "removed": []}
    other = _register(client)
    assert client.get("/v1/pub-visited-marks", **other).json() == {"visited": [], "removed": []}


@pytest.mark.django_db
def test_tick_is_neither_a_visit_nor_a_favourite_nor_xp(client):
    _put(client, _register(client))

    assert PubVisitedMark.objects.count() == 1
    assert PubVisit.objects.count() == 0
    assert PubFavorite.objects.count() == 0
    assert XpEvent.objects.count() == 0


@pytest.mark.django_db
def test_removed_tick_does_not_come_back_from_an_older_phone(client):
    auth = _register(client)
    _put(client, auth)
    removed = _put(client, auth, visited=False, updated_at="2026-06-13T10:00:00+02:00")
    assert removed.json() == {"deleted": True, "applied": True}

    assert _put(client, auth).json()["applied"] is False
    assert client.get("/v1/pub-visited-marks", **auth).json() == {
        "visited": [],
        "removed": [{"cache_key": _KEY, "updated_at": "2026-06-13T08:00:00+00:00"}],
    }


@pytest.mark.django_db
def test_cap_answers_a_retryable_409(client, settings):
    settings.PUB_VISITED_MARKS_PER_ACCOUNT_CAP = 1
    auth = _register(client)
    _put(client, auth)

    over = _put(client, auth, lat=49.1951, lng=16.6068)

    assert over.status_code == status.HTTP_409_CONFLICT
    assert over.json()["code"] == "visited_limit"


@pytest.mark.django_db(transaction=True)
def test_sign_in_merge_keeps_ticks_of_both_accounts(client):
    source_device, target_device = str(uuid.uuid4()), str(uuid.uuid4())
    source, target = _register(client, source_device), _register(client, target_device)
    _put(client, source)
    _put(client, source, lat=49.8, lng=18.3, visited=False)
    _put(client, target, lat=49.1951, lng=16.6068)

    with transaction.atomic():
        accounts._merge_anonymous_account(
            Account.objects.get(device_id=source_device),
            Account.objects.get(device_id=target_device),
        )

    body = client.get("/v1/pub-visited-marks", **target).json()
    assert {row["cache_key"] for row in body["visited"]} == {_KEY, geohash8(49.1951, 16.6068)}
    assert [row["cache_key"] for row in body["removed"]] == [geohash8(49.8, 18.3)]


@pytest.mark.django_db(transaction=True)
def test_export_and_account_deletion_cover_ticks(client):
    device = str(uuid.uuid4())
    auth = _register(client, device)
    _put(client, auth)
    _put(client, auth, lat=49.8, lng=18.3, visited=False)

    export = client.get("/v1/account/export", **auth).json()
    assert export["visited_marks"] == [_ITEM]
    assert [row["cache_key"] for row in export["removed_visited_marks"]] == [geohash8(49.8, 18.3)]

    accounts.hard_delete(Account.objects.get(device_id=device))
    assert PubVisitedMark.objects.count() == 0
    assert PubVisitedMarkTombstone.objects.count() == 0
