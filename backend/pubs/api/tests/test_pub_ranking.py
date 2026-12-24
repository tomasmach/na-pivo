"""Pub ranking: anonymous stars from PUT /v1/pub-ratings, rebuilt hourly, read at /v1/pubs/ranking."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from pubs.enrichment import geohash8
from pubs.models import Account, BeerProduct, PubDirectory, PubHours, PubRanking, PubReport
from pubs.pub_ranking import refresh_pub_ranking

TYGR = {"name": "U Zlatého tygra", "lat": 50.0876, "lng": 14.4214, "city": "Praha 1"}
PEGAS = {"name": "Pegas", "lat": 49.1962, "lng": 16.6077, "city": "Brno-střed"}
FLEKU = {"name": "U Fleků", "lat": 50.0786, "lng": 14.4176, "city": "Praha 2"}


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()
    yield
    cache.clear()


def _register(client: APIClient) -> tuple[str, Account]:
    resp = client.post("/v1/account", data={"device_id": str(uuid.uuid4())}, format="json")
    assert resp.status_code == status.HTTP_201_CREATED, resp.content
    return resp.json()["token"], Account.objects.get(public_id=resp.json()["id"])


def _auth(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def _directory(pub: dict) -> PubDirectory:
    return PubDirectory.objects.create(
        name=pub["name"],
        lat=pub["lat"],
        lng=pub["lng"],
        city=pub["city"],
        country="cz",
        venue_kind=PubHours.VenueKind.PUB,
        source="test",
        active=True,
        refreshed_at=timezone.now(),
    )


def _rate(client, pub: dict, token: str, **fields) -> dict:
    payload = {
        "name": pub["name"],
        "lat": pub["lat"],
        "lng": pub["lng"],
        "updated_at": timezone.now().isoformat(),
        **fields,
    }
    resp = client.put("/v1/pub-ratings", data=payload, format="json", **_auth(token))
    assert resp.status_code == status.HTTP_200_OK, resp.content
    return resp.json()


def _rate_many(client, pub: dict, stars: list[int], tags: list[str] | None = None) -> list[str]:
    tokens = []
    for value in stars:
        token, _ = _register(client)
        _rate(client, pub, token, stars=value, tags=tags or [])
        tokens.append(token)
    return tokens


def _ranking(client, token: str, query: str = "") -> dict:
    resp = client.get(f"/v1/pubs/ranking{query}", **_auth(token))
    assert resp.status_code == status.HTTP_200_OK, resp.content
    return resp.json()


@pytest.mark.django_db
def test_pub_ranking_needs_an_account(client):
    assert client.get("/v1/pubs/ranking").status_code == status.HTTP_401_UNAUTHORIZED
    token, _ = _register(client)
    assert client.get("/v1/pubs/ranking?order=drunk", **_auth(token)).status_code == 400


@pytest.mark.django_db
def test_ranking_counts_stars_only_from_active_accounts_once_and_never_thumbs(client):
    for pub in (TYGR, PEGAS, FLEKU):
        _directory(pub)
    tygr_tokens = _rate_many(client, TYGR, [5, 5, 4], tags=["well_poured", "regulars"])
    _rate_many(client, PEGAS, [2, 3, 2], tags=["slow_service"])
    # Two people with stars and three with only a private thumb stay out of the ranking.
    _rate_many(client, FLEKU, [5, 5])
    for _ in range(3):
        token, _ = _register(client)
        _rate(client, FLEKU, token, verdict="like")
    # Changing my stars replaces them; a departed account no longer counts.
    _rate(client, TYGR, tygr_tokens[2], stars=5)
    gone_token, gone = _register(client)
    _rate(client, PEGAS, gone_token, stars=1)
    Account.objects.filter(pk=gone.pk).update(status=Account.Status.PENDING_DELETION)

    assert refresh_pub_ranking() == 2
    assert refresh_pub_ranking() is None

    token, _ = _register(client)
    body = _ranking(client, token)
    assert body["early"] is True
    assert body["next_cursor"] is None
    assert body["cities"] == [{"name": "Brno", "count": 1}, {"name": "Praha", "count": 1}]
    top, bottom = body["items"]
    assert top == {
        "cache_key": PubRanking.objects.get(rank=1).cache_key,
        "name": "U Zlatého tygra",
        "city": "Praha",
        "lat": TYGR["lat"],
        "lng": TYGR["lng"],
        "rating_avg": 5.0,
        "rating_count": 3,
        "rank": 1,
        "position": 1,
        "move": None,
        "stars": [1.0, 0.0, 0.0, 0.0, 0.0],
        "top_tag": "well_poured",
        "brand_name": None,
    }
    assert bottom["name"] == "Pegas" and bottom["rating_count"] == 3
    assert bottom["rating_avg"] == pytest.approx(2.33, abs=0.01)
    assert bottom["top_tag"] == "slow_service"

    worst = _ranking(client, token, "?order=bottom&limit=1")
    assert [item["name"] for item in worst["items"]] == ["Pegas"]
    assert worst["next_cursor"] == 1
    assert _ranking(client, token, "?order=bottom&limit=1&cursor=1")["items"][0]["position"] == 2


@pytest.mark.django_db
def test_city_filter_counts_positions_inside_the_city_without_move(client):
    for pub in (TYGR, PEGAS, FLEKU):
        _directory(pub)
    _rate_many(client, PEGAS, [5, 5, 5])
    _rate_many(client, TYGR, [4, 4, 4])
    _rate_many(client, FLEKU, [3, 3, 3])
    refresh_pub_ranking(timezone.now() - timedelta(days=7), force=True)
    refresh_pub_ranking(force=True)

    token, _ = _register(client)
    national = _ranking(client, token)["items"]
    assert [(item["name"], item["move"]) for item in national] == [
        ("Pegas", 0),
        ("U Zlatého tygra", 0),
        ("U Fleků", 0),
    ]
    prague = _ranking(client, token, "?city=Praha")
    assert [(i["name"], i["rank"], i["position"], i["move"]) for i in prague["items"]] == [
        ("U Zlatého tygra", 2, 1, None),
        ("U Fleků", 3, 2, None),
    ]
    assert prague["cities"][0] == {"name": "Praha", "count": 2}
    assert _ranking(client, token, "?city=Ostrava")["items"] == []


@pytest.mark.django_db
def test_move_compares_with_last_weeks_final_order(client):
    _directory(TYGR)
    _directory(PEGAS)
    _rate_many(client, TYGR, [5, 5, 5])
    pegas_tokens = _rate_many(client, PEGAS, [3, 3, 3])
    refresh_pub_ranking(timezone.now() - timedelta(days=7), force=True)
    for token in pegas_tokens:
        _rate(client, PEGAS, token, stars=5)
    _rate_many(client, TYGR, [1, 1, 1])
    refresh_pub_ranking(force=True)

    token, _ = _register(client)
    items = _ranking(client, token)["items"]
    assert [(item["name"], item["move"]) for item in items] == [
        ("Pegas", 1),
        ("U Zlatého tygra", -1),
    ]


def _computed_at() -> dict:
    return dict(PubRanking.objects.values_list("name", "computed_at"))


@pytest.mark.django_db
def test_a_rebuild_saves_only_the_pubs_that_changed(client):
    for pub, stars in ((TYGR, [5, 5, 5]), (PEGAS, [4, 4, 4]), (FLEKU, [2, 2, 2])):
        _directory(pub)
        _rate_many(client, pub, stars)
    # Wednesday noon, so an hour later is the same ranking week.
    first = timezone.make_aware(datetime(2027, 1, 6, 12))
    assert refresh_pub_ranking(first) == 3

    second = first + timedelta(hours=2)
    assert refresh_pub_ranking(second) == 3
    assert sorted(_computed_at().values()) == [first, first, second]
    assert refresh_pub_ranking(second + timedelta(minutes=5)) is None

    _rate_many(client, FLEKU, [5] * 7)
    third = second + timedelta(hours=2)
    refresh_pub_ranking(third)
    assert PubRanking.objects.get(name="U Fleků").rank == 2
    assert _computed_at()["U Fleků"] == _computed_at()["Pegas"] == third
    assert _computed_at()["U Zlatého tygra"] < third

    next_week = first + timedelta(days=7)
    refresh_pub_ranking(next_week)
    assert set(_computed_at().values()) == {next_week}
    assert all(row.last_week_rank == row.rank for row in PubRanking.objects.all())


@pytest.mark.django_db
def test_hidden_and_private_pubs_stay_out(client, settings):
    settings.PUB_REPORT_GLOBAL_HIDE_THRESHOLD = 2
    _directory(TYGR)
    private = {"name": "Soukromý výčep u Pepy", "lat": 50.1, "lng": 14.5, "city": "Praha"}
    _rate_many(client, TYGR, [5, 5, 5])
    _rate_many(client, private, [5, 5, 5])
    for index in range(2):
        reporter = Account.objects.create(
            device_id=f"reporter-{index}", quorum_trusted_at=timezone.now() - timedelta(days=2)
        )
        PubReport.objects.create(
            account=reporter,
            cache_key=geohash8(TYGR["lat"], TYGR["lng"]),
            name=TYGR["name"],
            lat=TYGR["lat"],
            lng=TYGR["lng"],
            reason=PubReport.Reason.CLOSED,
        )

    assert refresh_pub_ranking(force=True) == 0
    token, _ = _register(client)
    body = _ranking(client, token)
    assert body["items"] == [] and body["cities"] == []
    assert not PubRanking.objects.exists()


@pytest.mark.django_db
def test_brand_is_the_brewery_the_pub_pours_most(client):
    _directory(TYGR)
    _rate_many(client, TYGR, [4, 4, 4])
    products = list(
        BeerProduct.objects.filter(active=True, brand__active=True).order_by("rank", "key")[:40]
    )
    by_brand: dict[int, list[BeerProduct]] = {}
    for product in products:
        by_brand.setdefault(product.brand_id, []).append(product)
    two_of_one = next(group for group in by_brand.values() if len(group) >= 2)[:2]
    other = next(group[0] for brand, group in by_brand.items() if brand != two_of_one[0].brand_id)
    token, _ = _register(client)
    for product in (*two_of_one, other):
        resp = client.post(
            "/v1/drinks",
            data={
                "client_id": str(uuid.uuid4()),
                "name": TYGR["name"],
                "lat": TYGR["lat"],
                "lng": TYGR["lng"],
                "city": "Praha",
                "beer": {"name": product.name, "price_czk": 62, "volume_ml": 500},
                "drank_at": timezone.now().replace(microsecond=0).isoformat(),
            },
            format="json",
            **_auth(token),
        )
        assert resp.status_code in (200, 201), resp.content

    refresh_pub_ranking(force=True)
    item = _ranking(client, token)["items"][0]
    assert item["brand_name"] == two_of_one[0].brand_name


@pytest.mark.django_db
def test_worker_command_also_refreshes_the_pub_ranking(client):
    _directory(TYGR)
    _rate_many(client, TYGR, [4, 4, 4])
    out = StringIO()
    call_command("refresh_beer_ranking", stdout=out)
    call_command("refresh_beer_ranking", stdout=out)
    assert "pub ranking: ranked=1" in out.getvalue()
    assert "pub ranking: fresh" in out.getvalue()


@pytest.mark.django_db
def test_a_rated_place_outside_the_catalogue_stays_out(client):
    flat = {"name": "U Honzy", "lat": 50.07, "lng": 14.45, "city": "Praha"}
    _rate_many(client, flat, [5, 5, 5])

    assert refresh_pub_ranking(force=True) == 0
    assert not PubRanking.objects.exists()
