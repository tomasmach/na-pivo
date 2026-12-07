"""GET /v1/me/wrapped/2026, the yearly beer recap (docs/wrapped-2026/README.md).

State goes through the endpoints the app uses: drinks via POST /v1/drinks,
sittings via POST /v1/pub-visits, friendships via the request flow, privacy via
/v1/friends/settings and /v1/friends/blocks. Each diary write runs with the
server clock a minute after the moment it records, as when the phone was online.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from pubs.api import wrapped_ranks
from pubs.api.wrapped import refresh_wrapped_ranks, wrapped_type
from pubs.models import Account, BeerBrand, BeerProduct, DrinkLog, PubDirectory, WrappedRank

PRAGUE = ZoneInfo("Europe/Prague")
URL = "/v1/me/wrapped/2026"


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture(autouse=True)
def _generous_throttle(settings):
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {
            **settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
            "account": "10000/min",
            "drinks": "10000/min",
            "pub_visits": "10000/min",
            "friends": "10000/min",
        },
    }


def _auth(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def _at(day: str, hour: int = 20, minute: int = 0) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}:00").replace(tzinfo=PRAGUE)


def _pub(index: int, name: str | None = None, city: str = "Praha") -> dict:
    return {"name": name or f"Hospoda {index}", "lat": 50.0 + index * 0.01, "lng": 14.4, "city": city}


TYGR = _pub(1, "U Zlatého tygra")
LOKAL = _pub(2, "Lokál Dlouhá")
CAP = _pub(3, "U Čápa", city="Brno")


def _register(client: APIClient, nickname: str | None = None, display_name: str = "") -> tuple[str, Account]:
    resp = client.post("/v1/account", data={"device_id": str(uuid.uuid4())}, format="json")
    assert resp.status_code == status.HTTP_201_CREATED, resp.content
    account = Account.objects.get(public_id=resp.json()["id"])
    if nickname or display_name:
        account.nickname = nickname
        account.display_name = display_name
        account.save(update_fields=["nickname", "display_name"])
    return resp.json()["token"], account


def _post_at(client: APIClient, token: str, path: str, payload: dict, server_at: datetime) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(timezone, "now", lambda: server_at)
        resp = client.post(path, data=payload, format="json", **_auth(token))
    assert resp.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED), resp.content


def _beer(
    client: APIClient,
    token: str,
    at: datetime,
    pub: dict | None = None,
    *,
    name: str = "Pilsner Urquell",
    price: int | None = None,
    volume: int | None = 500,
    drink_type: str = "beer",
    posted_at: datetime | None = None,
) -> str:
    item: dict = {"name": name}
    if volume is not None:
        item["volume_ml"] = volume
    if price is not None:
        item["price_czk"] = price
    payload = {
        "client_id": str(uuid.uuid4()),
        "drink_type": drink_type,
        "beer": item,
        "drank_at": at.isoformat(),
        **(pub if pub is not None else {"place_context": "private"}),
    }
    _post_at(client, token, "/v1/drinks", payload, posted_at or at + timedelta(minutes=1))
    return payload["client_id"]


def _visit(client: APIClient, token: str, at: datetime, pub: dict) -> None:
    payload = {
        "client_id": str(uuid.uuid4()),
        **pub,
        "started_at": at.isoformat(),
        "updated_at": at.isoformat(),
    }
    _post_at(client, token, "/v1/pub-visits", payload, at + timedelta(minutes=1))


def _befriend(client: APIClient, token: str, other_token: str, other_nickname: str) -> None:
    request = client.post("/v1/friends/requests", data={"nickname": other_nickname}, format="json", **_auth(token))
    assert request.status_code == status.HTTP_201_CREATED, request.content
    accepted = client.post(f"/v1/friends/requests/{request.json()['id']}/accept", **_auth(other_token))
    assert accepted.status_code == status.HTTP_200_OK, accepted.content


def _wrapped(client: APIClient, token: str, **params) -> dict:
    resp = client.get(URL, params, **_auth(token))
    assert resp.status_code == status.HTTP_200_OK, resp.content
    return resp.json()


@pytest.mark.django_db
def test_requires_auth(client):
    assert client.get(URL).status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
@pytest.mark.parametrize("year", [2025, 2027])
def test_only_2026_exists(client, year):
    token, _ = _register(client)

    resp = client.get(f"/v1/me/wrapped/{year}", **_auth(token))

    assert resp.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_anonymous_account_without_beers_gets_zeroes_and_null_cards(client):
    token, _ = _register(client)

    assert _wrapped(client, token) == {
        "year": 2026,
        "beers": 0,
        "evening_count": 0,
        "liters": 0,
        "spend_czk": None,
        "one_night": None,
        "evenings": None,
        "pub": None,
        "beer": None,
        "crew": None,
        "night": None,
        "compare": None,
        "type": "pohodar",
    }


@pytest.mark.django_db
def test_new_year_follows_the_four_oclock_drinking_day(client):
    token, _ = _register(client)
    _beer(client, token, _at("2026-01-01", 3, 30), TYGR)
    _beer(client, token, _at("2026-01-01", 4, 0), TYGR)
    _beer(client, token, _at("2026-06-10"), TYGR)
    _beer(client, token, _at("2027-01-01", 2, 0), TYGR)
    _beer(client, token, _at("2027-01-01", 4, 30), TYGR)

    body = _wrapped(client, token)

    assert body["beers"] == 3
    assert body["evening_count"] == 3
    assert body["evenings"] == {
        "count": 3,
        "by_weekday": [0, 0, 1, 2, 0, 0, 0],
        "top_weekday": 3,
        "top_month": 1,
    }
    assert body["night"] == {"pub": "U Zlatého tygra", "day": "2026-12-31", "beers": 1}


@pytest.mark.django_db
def test_suspect_and_non_beer_drinks_do_not_count(client):
    token, account = _register(client)
    day = _at("2026-09-12")
    _beer(client, token, day, LOKAL)
    suspect = _beer(client, token, day + timedelta(minutes=30), LOKAL, posted_at=day + timedelta(days=61))
    _beer(client, token, day + timedelta(minutes=40), LOKAL, name="Kofola", drink_type="soft_drink", volume=300)
    _beer(client, token, day + timedelta(minutes=50), LOKAL, name="Frankovka", drink_type="wine", volume=200)
    assert DrinkLog.objects.get(account=account, client_id=suspect).is_suspect

    body = _wrapped(client, token)

    assert body["beers"] == 1
    assert body["liters"] == 0.5
    assert body["one_night"] == {"day": "2026-09-12", "pub": "Lokál Dlouhá"}
    assert body["type"] == "na-jedno"


@pytest.mark.django_db
def test_outside_pub_beers_count_to_beers_and_evenings_but_never_pubs(client):
    token, _ = _register(client)
    for minute in (0, 20, 40):
        _beer(client, token, _at("2026-07-04", 20, minute))
    _beer(client, token, _at("2026-07-10"), TYGR)
    _beer(client, token, _at("2026-07-17"), TYGR)

    body = _wrapped(client, token)

    assert body["beers"] == 5
    assert body["evening_count"] == 3
    assert body["evenings"]["count"] == 3
    assert body["pub"] == {"name": "U Zlatého tygra", "evenings": 2, "total_evenings": 3, "pubs": 1, "cities": 1}
    assert body["night"] == {"pub": None, "day": "2026-07-04", "beers": 3}


@pytest.mark.django_db
def test_unknown_volume_counts_as_half_a_litre_and_spend_needs_a_price(client):
    token, _ = _register(client)
    _beer(client, token, _at("2026-08-01", 20, 0), TYGR, volume=330)
    _beer(client, token, _at("2026-08-01", 20, 30), TYGR, volume=None)
    _beer(client, token, _at("2026-08-01", 21, 0), TYGR, volume=400)

    unpriced = _wrapped(client, token)
    _beer(client, token, _at("2026-08-02", 20, 0), TYGR, price=49)
    _beer(client, token, _at("2026-08-02", 20, 30), TYGR, price=52)
    priced = _wrapped(client, token)

    assert unpriced["liters"] == 1.0
    assert unpriced["spend_czk"] is None
    assert priced["liters"] == 2.0
    assert priced["spend_czk"] == 101


@pytest.mark.django_db
def test_one_night_card_needs_at_most_four_beers_on_one_day_in_one_pub(client):
    token, _ = _register(client)
    for minute in (0, 15, 30, 45):
        _beer(client, token, _at("2026-09-12", 19, minute), TYGR)
    four = _wrapped(client, token)
    _beer(client, token, _at("2026-09-12", 20, 0), TYGR)
    five = _wrapped(client, token)

    split_token, _ = _register(client)
    _beer(client, split_token, _at("2026-09-12", 19), TYGR)
    _beer(client, split_token, _at("2026-09-12", 21), LOKAL)
    outside_token, _ = _register(client)
    _beer(client, outside_token, _at("2026-09-12", 19), TYGR)
    _beer(client, outside_token, _at("2026-09-12", 23))

    assert four["one_night"] == {"day": "2026-09-12", "pub": "U Zlatého tygra"}
    assert four["evening_count"] == 1
    assert four["evenings"] is None
    assert four["type"] == "na-jedno"
    assert five["one_night"] is None
    assert five["type"] != "na-jedno"
    assert _wrapped(client, split_token)["one_night"] is None
    assert _wrapped(client, outside_token)["one_night"] is None


@pytest.mark.django_db
def test_evenings_and_night_cards_need_three_evenings(client):
    token, _ = _register(client)
    _beer(client, token, _at("2026-10-05"), TYGR)
    _beer(client, token, _at("2026-10-06"), TYGR)
    two = _wrapped(client, token)
    for minute in (0, 20, 40):
        _beer(client, token, _at("2026-11-13", 20, minute), TYGR)
    three = _wrapped(client, token)

    assert two["evening_count"] == 2
    assert two["evenings"] is None
    assert two["night"] is None
    assert three["evening_count"] == 3
    assert three["evenings"] == {
        "count": 3,
        "by_weekday": [1, 1, 0, 0, 1, 0, 0],
        "top_weekday": 4,
        "top_month": 11,
    }
    assert three["night"] == {"pub": "U Zlatého tygra", "day": "2026-11-13", "beers": 3}


@pytest.mark.django_db
def test_pub_card_needs_two_evenings_in_one_pub_and_counts_cities(client):
    token, _ = _register(client)
    ostrava = _pub(4, "Pod Haldou", city="")
    _beer(client, token, _at("2026-03-01"), TYGR)
    _beer(client, token, _at("2026-03-02"), CAP)
    _beer(client, token, _at("2026-03-03"), ostrava)
    PubDirectory.objects.create(
        name="Pod Haldou", lat=ostrava["lat"], lng=ostrava["lng"], city="Ostrava",
        country="CZ", source="test", refreshed_at=timezone.now(),
    )
    one_each = _wrapped(client, token)
    _beer(client, token, _at("2026-03-08"), {**TYGR, "name": "Tygr"})
    two = _wrapped(client, token)

    assert one_each["pub"] is None
    assert two["pub"] == {"name": "Tygr", "evenings": 2, "total_evenings": 4, "pubs": 3, "cities": 3}


@pytest.mark.django_db
def test_top_pub_tie_prefers_more_beers_then_the_most_recent(client):
    token, _ = _register(client)
    _beer(client, token, _at("2026-04-01"), TYGR)
    _beer(client, token, _at("2026-04-02"), TYGR)
    _beer(client, token, _at("2026-04-03"), LOKAL)
    _beer(client, token, _at("2026-04-04"), LOKAL)
    recent = _wrapped(client, token)
    _beer(client, token, _at("2026-04-01", 21), TYGR)
    more_beers = _wrapped(client, token)

    assert recent["pub"]["name"] == "Lokál Dlouhá"
    assert more_beers["pub"]["name"] == "U Zlatého tygra"


@pytest.mark.django_db
def test_beer_card_groups_kinds_and_folds_the_rest(client):
    token, _ = _register(client)
    names = [
        "Pilsner Urquell", "Plzeň", "Pilsner Urquell", "Plzeň",
        "Zkušební Alfa", "Zkušební Alfa", "  zkušební   ALFA ",
    ]
    for minute, name in enumerate(names):
        _beer(client, token, _at("2026-05-01", 18, minute * 5), TYGR, name=name)
    _beer(client, token, _at("2026-05-02", 18), TYGR, name="Zkušební Beta")
    _beer(client, token, _at("2026-05-02", 18, 10), TYGR, name="Zkušební Beta")
    two_others = _wrapped(client, token)
    _beer(client, token, _at("2026-05-03", 18), TYGR, name="Zkušební Gama")
    _beer(client, token, _at("2026-05-03", 18, 10), TYGR, name="Zkušební Delta")
    folded = _wrapped(client, token)

    four_token, _ = _register(client)
    for minute in range(4):
        _beer(client, four_token, _at("2026-05-01", 18, minute * 5), TYGR)
    with_four = _wrapped(client, four_token)

    assert with_four["beer"] is None
    assert two_others["beer"] == {
        "name": "Pilsner Urquell",
        "count": 4,
        "total": 9,
        "others": [{"name": "Zkušební Alfa", "count": 3}, {"name": "Zkušební Beta", "count": 2}],
        "rest": None,
    }
    assert folded["beer"]["others"] == [
        {"name": "Zkušební Alfa", "count": 3},
        {"name": "Zkušební Beta", "count": 2},
    ]
    assert folded["beer"]["rest"] == {"kinds": 2, "count": 2}
    assert folded["beer"]["total"] == 11


@pytest.mark.django_db
def test_beer_logged_before_it_entered_the_catalog_stays_one_kind(client):
    token, account = _register(client)
    for minute in (0, 10, 20):
        _beer(client, token, _at("2026-05-01", 18, minute), TYGR, name="Zkušební Omega")
    brand = BeerBrand.objects.get(key="pilsner-urquell")
    BeerProduct.objects.create(
        key="zkusebni-omega", brand=brand, brand_key=brand.key, brand_name=brand.name,
        name="Zkušební Omega", aliases=["Zkušební Omega"],
    )
    _beer(client, token, _at("2026-05-02", 18), TYGR, name="Zkušební Omega")
    _beer(client, token, _at("2026-05-02", 18, 10), TYGR, name="Zkušební Omega")
    assert sorted(account.drinks.values_list("beer_product_key", flat=True)) == ["", "", "", "zkusebni-omega", "zkusebni-omega"]

    beer = _wrapped(client, token)["beer"]

    assert beer == {"name": "Zkušební Omega", "count": 5, "total": 5, "others": [], "rest": None}


@pytest.mark.django_db
def test_crew_card_counts_shared_evenings_with_visible_friends_only(client):
    my_token, _ = _register(client, "jaja")
    pepa_token, _ = _register(client, "pepa", "Pepa")
    ghost_token, _ = _register(client, "duch")
    private_token, _ = _register(client, "tajny")
    blocked_token, blocked = _register(client, "blok")
    stranger_token, _ = _register(client, "cizi")
    for token, nickname in (
        (pepa_token, "pepa"), (ghost_token, "duch"), (private_token, "tajny"), (blocked_token, "blok"),
    ):
        _befriend(client, my_token, token, nickname)
    days = ["2026-06-01", "2026-06-02", "2026-06-03"]
    for day in days:
        _beer(client, my_token, _at(day), TYGR)
    _beer(client, my_token, _at("2026-06-03", 21), TYGR)
    _beer(client, my_token, _at("2026-06-04"), LOKAL)
    alone = _wrapped(client, my_token)

    _beer(client, pepa_token, _at("2026-06-01", 21), TYGR)
    _visit(client, pepa_token, _at("2026-06-04", 19), LOKAL)
    _beer(client, pepa_token, _at("2026-06-02"), CAP)
    for token in (ghost_token, private_token, blocked_token, stranger_token):
        for day in days:
            _beer(client, token, _at(day, 21), TYGR)
    assert client.patch("/v1/friends/settings", {"ghost_mode": True}, format="json", **_auth(ghost_token)).status_code == 200
    assert client.patch(
        "/v1/friends/settings", {"share_drinks_with_parta": False}, format="json", **_auth(private_token)
    ).status_code == 200
    assert client.post(
        "/v1/friends/blocks", {"account_id": str(blocked.public_id)}, format="json", **_auth(my_token)
    ).status_code == 200

    body = _wrapped(client, my_token)

    assert alone["crew"] is None
    assert body["crew"] == {"name": "Pepa", "evenings": 2}
    assert body["pub"]["evenings"] == 3
    assert body["type"] == "partak"


@pytest.mark.django_db
def test_crew_tie_prefers_the_more_recent_shared_evening_and_falls_back_to_nickname(client):
    my_token, _ = _register(client, "jaja")
    early_token, _ = _register(client, "brzky", "Brzký")
    late_token, _ = _register(client, "pozdni")
    _befriend(client, my_token, early_token, "brzky")
    _befriend(client, my_token, late_token, "pozdni")
    _beer(client, my_token, _at("2026-02-01"), TYGR)
    _beer(client, my_token, _at("2026-02-08"), TYGR)
    _beer(client, early_token, _at("2026-02-01", 21), TYGR)
    _visit(client, late_token, _at("2026-02-08", 19), TYGR)

    assert _wrapped(client, my_token)["crew"] == {"name": "pozdni", "evenings": 1}


@pytest.mark.django_db
def test_drinks_pending_delete_on_the_device_do_not_count(client):
    token, _ = _register(client)
    for minute in (0, 10, 20, 30):
        _beer(client, token, _at("2026-09-20", 19, minute), TYGR)
    removed = _beer(client, token, _at("2026-09-20", 19, 40), TYGR)

    body = _wrapped(client, token, exclude_client_ids=f"{removed},not-a-uuid")

    assert body["beers"] == 4
    assert body["one_night"] == {"day": "2026-09-20", "pub": "U Zlatého tygra"}


_BASE = {
    "beers": 20,
    "evenings": 10,
    "shared_evenings": 0,
    "top_pub_evenings": 1,
    "top_beer_count": 5,
    "kinds": 4,
    "pubs": 4,
    "cities": 1,
}


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, "pohodar"),
        ({"beers": 0, "evenings": 0, "top_beer_count": 0, "kinds": 0, "pubs": 0, "cities": 0}, "pohodar"),
        ({"beers": 4, "top_beer_count": 1}, "na-jedno"),
        ({"beers": 5, "top_beer_count": 1}, "pohodar"),
        ({"shared_evenings": 2, "evenings": 5}, "partak"),
        ({"shared_evenings": 2, "evenings": 6}, "pohodar"),
        ({"shared_evenings": 1, "evenings": 2}, "pohodar"),
        ({"top_pub_evenings": 3, "evenings": 6}, "stamgast"),
        ({"top_pub_evenings": 3, "evenings": 7}, "pohodar"),
        ({"top_pub_evenings": 2, "evenings": 3}, "pohodar"),
        ({"top_beer_count": 12}, "klasik"),
        ({"top_beer_count": 11}, "pohodar"),
        ({"kinds": 8}, "ochutnavac"),
        ({"kinds": 5, "top_beer_count": 6}, "ochutnavac"),
        ({"kinds": 5, "top_beer_count": 7}, "pohodar"),
        ({"pubs": 8}, "objevitel"),
        ({"cities": 3}, "objevitel"),
        ({"pubs": 5, "evenings": 8}, "objevitel"),
        ({"pubs": 5, "evenings": 9}, "pohodar"),
        ({"pubs": 7, "evenings": 20}, "pohodar"),
        ({"beers": 4, "top_beer_count": 4, "shared_evenings": 2, "evenings": 2, "top_pub_evenings": 2}, "na-jedno"),
        ({"shared_evenings": 4, "top_pub_evenings": 6}, "partak"),
        ({"top_pub_evenings": 5, "top_beer_count": 20}, "stamgast"),
        ({"top_beer_count": 12, "kinds": 8}, "klasik"),
        ({"kinds": 8, "pubs": 8, "cities": 3}, "ochutnavac"),
    ],
)
def test_type_rules_first_match_wins(overrides, expected):
    assert wrapped_type(**{**_BASE, **overrides}) == expected


@pytest.fixture
def _small_crowd(monkeypatch):
    monkeypatch.setattr(wrapped_ranks, "RANK_MIN_PEOPLE", 4)
    monkeypatch.setattr(wrapped_ranks, "PUB_RANK_MIN_PEOPLE", 4)


def _year_of(client: APIClient, beers_per_evening: list[int], pub: dict = TYGR) -> str:
    token, _ = _register(client)
    for evening, count in enumerate(beers_per_evening):
        for i in range(count):
            _beer(client, token, _at(f"2026-03-{evening + 1:02d}", 20, i), pub)
    return token


@pytest.mark.django_db
@pytest.mark.usefixtures("_small_crowd")
def test_compare_praises_only_the_top_quarter_and_shares_nothing_but_the_share(client):
    heavy = _year_of(client, [6, 5, 4, 3])
    middle = _year_of(client, [2, 2, 2])
    for _ in range(2):
        _year_of(client, [1, 1, 1])
    assert set(_wrapped(client, heavy)["compare"].values()) == {None}

    assert refresh_wrapped_ranks() == 5
    assert refresh_wrapped_ranks() is None
    compare = _wrapped(client, heavy)["compare"]
    assert compare["beers"] == {"top_percent": 25.0, "people": 4}
    assert compare["evenings"] == {"top_percent": 25.0, "people": 4}
    assert compare["night"] == {"top_percent": 25.0, "people": 4}
    assert compare["beer_fans"] == {"top_percent": 25.0, "people": 4}
    assert compare["pub_regulars"] == {"top_percent": 25.0, "people": 4}
    assert _wrapped(client, middle)["compare"]["beers"] is None


@pytest.mark.django_db
def test_compare_needs_enough_people(client):
    heavy = _year_of(client, [6, 5, 4, 3])
    _year_of(client, [1, 1, 1])
    refresh_wrapped_ranks()

    compare = _wrapped(client, heavy)["compare"]
    assert compare == {"beers": None, "evenings": None, "night": None, "beer_fans": None, "pub_regulars": None}


@pytest.mark.django_db
@pytest.mark.usefixtures("_small_crowd")
def test_compare_counts_everyone_who_reached_the_same_number(client):
    first = _year_of(client, [3, 3, 3])
    _year_of(client, [3, 3, 3])
    for _ in range(2):
        _year_of(client, [1])
    refresh_wrapped_ranks()

    assert _wrapped(client, first)["compare"]["beers"] is None


@pytest.mark.django_db
def test_ranks_count_evenings_by_the_recap_drinking_day_across_dst(client):
    token, _ = _register(client)
    _beer(client, token, _at("2026-03-28", 22), TYGR)
    _beer(client, token, _at("2026-03-29", 4, 30), TYGR)
    refresh_wrapped_ranks()

    assert _wrapped(client, token)["evening_count"] == 2
    assert WrappedRank.objects.get(year=2026, measure="evenings", subject="").spread == [[2, 1]]
