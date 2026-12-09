"""
Tests for the drink-logging endpoint (GET/POST /v1/drinks): per-user DrinkLog rows
plus the server-side merge of each drunk beer into the pub's community menu
(PubCommunityData.beers).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone as dj_timezone
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework.throttling import ScopedRateThrottle

from pubs.api.ugc_consent import UGC_POLICY_HEADER
from pubs.api.views import DrinksView, _merge_drink_into_menu
from pubs.enrichment import geohash8
from pubs.models import (
    Account,
    BeerBrand,
    BeerProduct,
    CanonicalPub,
    DrinkLog,
    OfflineMutationTombstone,
    PubAlias,
    PubBeerBrand,
    PubBeerProduct,
    PubCommunityData,
    PubPriceIndex,
)

from .query_helpers import count_beer_catalog_selects

_DEVICE_ID = "3f8b1c2e-4d5a-6789-0abc-def012345678"
_CLIENT_ID = "9a7b6c5d-4e3f-2a1b-0c9d-8e7f6a5b4c3d"
_NAME = "U Zlatého tygra"
_LAT = 50.0876
_LNG = 14.4214
_KEY = geohash8(_LAT, _LNG)
_DRANK_AT = dj_timezone.now().replace(microsecond=0)


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    # DrinksView is per-IP throttled (scope "drinks") and DRF stores the request
    # history in the default cache. Clear it around every test so the shared
    # 127.0.0.1 counter never bleeds across tests as this file grows.
    cache.clear()
    yield
    cache.clear()


def _register(client: APIClient, device_id: str = _DEVICE_ID) -> str:
    resp = client.post("/v1/account", data={"device_id": device_id}, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    return resp.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


@pytest.mark.django_db
def test_catalog_names_round_trip_through_private_drinks(client):
    """The released counter submits directory/menu names without truncation."""
    token = _register(client)
    pub_name = "Hospoda " + "a" * 247
    beer_name = "Ležák " + "b" * 154
    brand = BeerBrand.objects.get(key="pilsner-urquell")
    BeerProduct.objects.create(
        key="long-catalog-name", brand=brand, brand_key=brand.key, brand_name=brand.name,
        name=beer_name, aliases=["longcatalog"],
    )
    suggestion = client.get("/v1/beer-brands/suggest", {"q": "longcatalog"}).json()["suggestions"][0]
    assert suggestion["name"] == beer_name
    payload = _payload(name=pub_name, beer={"name": suggestion["name"], "price_czk": 62, "volume_ml": 500})

    created = client.post("/v1/drinks", data=payload, format="json", **_auth(token))
    assert created.status_code == 201, created.json()
    duplicate = client.post("/v1/drinks", data=payload, format="json", **_auth(token))
    assert duplicate.status_code == 200
    assert duplicate.json()["duplicate"] is True
    assert DrinkLog.objects.count() == 1
    assert PubCommunityData.objects.count() == 0
    drink = client.get("/v1/drinks", **_auth(token)).json()["drinks"][0]
    assert drink["name"] == pub_name
    assert drink["beer"]["name"] == beer_name

    updated = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": beer_name[:-1] + "c"},
        format="json",
        **_auth(token),
    )
    assert updated.status_code == 200, updated.json()
    assert DrinkLog.objects.get().beer_name == beer_name[:-1] + "c"


@pytest.mark.django_db
def test_custom_beer_volume_can_be_corrected_without_losing_private_history(client):
    token = _register(client)
    payload = _payload(beer={"name": "Plzeň", "price_czk": 62, "volume_ml": 450})
    created = client.post("/v1/drinks", data=payload, format="json", **_auth(token))
    assert created.status_code == 201
    renamed = client.patch(
        f"/v1/drinks/{_CLIENT_ID}", data={"beer_name": "Kozel 11"}, format="json", **_auth(token),
    )
    assert renamed.status_code == 200, renamed.json()
    resized = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"drink_type": "beer", "volume_ml": 475}, format="json", **_auth(token),
    )
    assert resized.status_code == 200, resized.json()
    drink = DrinkLog.objects.get()
    assert (drink.beer_name, drink.volume_ml) == ("Kozel 11", 475)
    assert PubCommunityData.objects.count() == 0
    assert PubBeerBrand.objects.count() == 0
    assert PubBeerProduct.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("overrides", [
    {"name": "n" * 256},
    {"beer": {"name": "b" * 161}},
])
def test_drink_catalog_compatibility_keeps_payload_bounds(client, overrides):
    token = _register(client)
    response = client.post("/v1/drinks", data=_payload(**overrides), format="json", **_auth(token))
    assert response.status_code == 400
    assert DrinkLog.objects.count() == 0


@pytest.mark.django_db
def test_drink_validation_diagnostics_exclude_submitted_values(client, caplog):
    token = _register(client)
    payload = _payload(
        name="n" * 256,
        drink_type="private-user-value",
        beer={"name": "private-beer-name", "price_czk": 0},
    )
    response = client.post("/v1/drinks", data=payload, format="json", **_auth(token))
    assert response.status_code == 400
    assert response.json()["code"] == "drink_validation_failed"
    assert response.json()["validation_errors"] == [
        {"field": "name", "code": "max_length"},
        {"field": "drink_type", "code": "invalid_choice"},
        {"field": "beer.price_czk", "code": "min_value"},
    ]
    assert "drinks: validation rejected" in caplog.text
    for private_value in (token, payload["name"], payload["drink_type"], "private-beer-name", str(_LAT), str(_LNG), _CLIENT_ID):
        assert private_value not in caplog.text
    assert DrinkLog.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(("drink_type", "volume_ml", "stored"), [
    ("beer", 500, 500),
    ("beer", 330.5, 330),
    ("beer", "500", 500),
    ("beer", "abc", None),
    ("beer", 5, None),
    ("beer", 99999, None),
    ("beer", True, None),
    ("beer", [500], None),
    ("beer", {"ml": 500}, None),
    ("shot", 40, 40),
    ("shot", 250, None),
])
def test_released_client_drink_survives_any_volume(client, drink_type, volume_ml, stored):
    """A queued drink is dropped forever on 400, so its size never rejects it."""
    token = _register(client)
    payload = _payload(drink_type=drink_type, beer={"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": volume_ml})
    response = client.post("/v1/drinks", data=payload, format="json", **_auth(token))
    assert response.status_code == status.HTTP_201_CREATED, response.json()
    assert DrinkLog.objects.get(client_id=_CLIENT_ID).volume_ml == stored

    listed = client.get("/v1/drinks", **_auth(token)).json()["drinks"]
    assert [drink["beer"]["volume_ml"] for drink in listed] == [stored]


@pytest.mark.django_db
@pytest.mark.parametrize(("update", "stored"), [
    ({"volume_ml": 330.5}, 330),
    ({"volume_ml": "abc"}, None),
    ({"volume_ml": 99999}, None),
    ({"drink_type": "shot", "volume_ml": 250}, None),
    ({"drink_type": "shot"}, None),
])
def test_queued_drink_edit_survives_any_volume(client, update, stored):
    token = _register(client)
    created = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert created.status_code == status.HTTP_201_CREATED
    response = client.patch(f"/v1/drinks/{_CLIENT_ID}", data=update, format="json", **_auth(token))
    assert response.status_code == status.HTTP_200_OK, response.json()
    drink = DrinkLog.objects.get()
    assert drink.volume_ml == stored
    assert drink.drink_type == update.get("drink_type", "beer")


@pytest.mark.django_db
def test_legacy_snapshot_read_remains_complete_without_pagination(client):
    token = _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    DrinkLog.objects.bulk_create(
        [
            DrinkLog(
                account=account,
                client_id=uuid.uuid4(),
                cache_key=None,
                name="",
                place_context=DrinkLog.PlaceContext.PRIVATE,
                beer_name="Ležák",
                drank_at=dj_timezone.now(),
            )
            for _ in range(501)
        ]
    )

    response = client.get("/v1/drinks", **_auth(token))

    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()["drinks"]) == 501
    assert "truncated" not in response.json()


def _payload(**overrides):
    data = {
        "client_id": _CLIENT_ID,
        "name": _NAME,
        "lat": _LAT,
        "lng": _LNG,
        "city": "Praha",
        "external_id": "mapy:50.08755,14.42141",
        "beer": {"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500},
        "drank_at": _DRANK_AT.isoformat(),
    }
    data.update(overrides)
    return data


def _non_pub_payload(**overrides):
    data = {
        "client_id": _CLIENT_ID,
        "place_context": "private",
        "beer": {
            "name": "Pilsner Urquell",
            "volume_ml": 500,
            "serving_type": "bottle",
        },
        "drank_at": _DRANK_AT.isoformat(),
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# Merge helper (unit) — exercises the core community-sourcing logic directly.
# ---------------------------------------------------------------------------


def test_merge_appends_to_empty_menu():
    beers: list[dict] = []
    changed = _merge_drink_into_menu(beers, {"name": "Kozel", "price_czk": 40, "volume_ml": 500})
    assert changed is True
    assert beers == [{"name": "Kozel", "price_czk": 40, "volume_ml": 500}]


def test_merge_updates_price_same_name_and_volume_case_insensitive():
    beers = [{"name": "Pilsner Urquell", "price_czk": 59, "volume_ml": 500}]
    changed = _merge_drink_into_menu(
        beers, {"name": "  pilsner urquell  ", "price_czk": 65, "volume_ml": 500}
    )
    assert changed is True
    assert beers == [{"name": "Pilsner Urquell", "price_czk": 65, "volume_ml": 500}]


def test_merge_same_name_different_volume_is_separate_entry():
    beers = [{"name": "Kozel", "price_czk": 45, "volume_ml": 330}]
    changed = _merge_drink_into_menu(beers, {"name": "Kozel", "price_czk": 55, "volume_ml": 500})
    assert changed is True
    assert beers == [
        {"name": "Kozel", "price_czk": 45, "volume_ml": 330},
        {"name": "Kozel", "price_czk": 55, "volume_ml": 500},
    ]


def test_merge_skips_when_menu_full():
    beers = [
        {"name": f"Beer {i}", "price_czk": 40, "volume_ml": 500} for i in range(12)
    ]
    changed = _merge_drink_into_menu(beers, {"name": "New", "price_czk": 50, "volume_ml": 330})
    assert changed is False
    assert len(beers) == 12


# ---------------------------------------------------------------------------
# Auth + validation
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_log_requires_account_token(client):
    resp = client.post("/v1/drinks", data=_payload(), format="json")
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED
    assert DrinkLog.objects.count() == 0
    assert PubCommunityData.objects.count() == 0


@pytest.mark.django_db
def test_get_returns_only_the_accounts_authoritative_drink_snapshot(client):
    token = _register(client)
    created = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert created.status_code == status.HTTP_201_CREATED

    other_client = APIClient()
    other_token = _register(
        other_client,
        device_id="11112222-3333-4444-5555-666677778888",
    )
    other_client.post(
        "/v1/drinks",
        data=_payload(client_id="11111111-2222-4333-8444-555555555555"),
        format="json",
        **_auth(other_token),
    )

    response = client.get("/v1/drinks", **_auth(token))

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "drinks": [
            {
                "client_id": _CLIENT_ID,
                "evening_client_id": None,
                "cache_key": _KEY,
                "name": _NAME,
                "lat": _LAT,
                "lng": _LNG,
                "city": "Praha",
                "external_id": "mapy:50.08755,14.42141",
                "place_context": "pub",
                "drink_type": "beer",
                "beer": {
                    "name": "Pilsner Urquell",
                    "price_czk": 62,
                    "volume_ml": 500,
                    "serving_type": "unknown",
                },
                "drank_at": _DRANK_AT.isoformat(),
                "is_suspect": False,
            }
        ]
    }


@pytest.mark.django_db
def test_get_drinks_requires_account_token(client):
    response = client.get("/v1/drinks")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_log_validation_errors(client):
    token = _register(client)

    price_zero = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Pilsner", "price_czk": 0, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )
    price_too_high = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Pilsner", "price_czk": 5000, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )
    missing_client_id = client.post(
        "/v1/drinks",
        data={k: v for k, v in _payload().items() if k != "client_id"},
        format="json",
        **_auth(token),
    )
    missing_beer = client.post(
        "/v1/drinks",
        data={k: v for k, v in _payload().items() if k != "beer"},
        format="json",
        **_auth(token),
    )
    bad_lat = client.post(
        "/v1/drinks", data=_payload(lat=999), format="json", **_auth(token)
    )

    for resp in (
        price_zero,
        price_too_high,
        missing_client_id,
        missing_beer,
        bad_lat,
    ):
        assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert DrinkLog.objects.count() == 0
    assert PubCommunityData.objects.count() == 0


@pytest.mark.django_db
def test_pub_quick_add_without_price_preserves_drink_without_publishing_menu(client):
    token = _register(client)

    response = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Pilsner", "volume_ml": 500}),
        format="json",
        **_auth(token),
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert response.json()["menu_updated"] is False
    drink = DrinkLog.objects.get()
    assert drink.name == _NAME
    assert drink.beer_name == "Pilsner Urquell"
    assert drink.price_czk is None
    assert drink.volume_ml == 500
    assert PubCommunityData.objects.count() == 0
    assert PubBeerBrand.objects.count() == 0
    assert PubBeerProduct.objects.count() == 0
    assert PubPriceIndex.objects.count() == 0


# ---------------------------------------------------------------------------
# Happy path + community-menu merge
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_log_creates_drink_and_community_row_when_none_exists(client):
    token = _register(client)
    resp = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))

    assert resp.status_code == status.HTTP_201_CREATED
    body = resp.json()
    assert body == {
        "accepted": True,
        "duplicate": False,
        "limited": False,
        "cache_key": _KEY,
        "place_context": "pub",
        "serving_type": "unknown",
        "menu_updated": True,
        "pivar": {
            "xp": 75,
            "level": 1,
            "title": "Zelenáč",
            "xp_into_level": 75,
            "xp_for_next_level": 150,
            "xp_awarded": 75,
        },
    }

    drink = DrinkLog.objects.get()
    assert drink.account == Account.objects.get(device_id=_DEVICE_ID)
    assert str(drink.client_id) == _CLIENT_ID
    assert drink.cache_key == _KEY
    assert drink.name == _NAME
    assert drink.city == "Praha"
    assert drink.external_id == "mapy:50.08755,14.42141"
    assert drink.beer_name == "Pilsner Urquell"
    assert drink.price_czk == 62
    assert drink.volume_ml == 500
    assert drink.drank_at == _DRANK_AT

    # A community row was created holding just this beer; hours untouched.
    row = PubCommunityData.objects.get()
    assert row.cache_key == _KEY
    assert row.name == _NAME
    assert row.beers == [{"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500}]
    assert row.beers_updated_at is not None
    assert row.hours_json is None
    assert row.opening_hours_raw == ""
    assert row.account == Account.objects.get(device_id=_DEVICE_ID)

    price = PubPriceIndex.objects.get(cache_key=_KEY)
    assert price.price_czk == 62
    assert price.volume_ml == 500
    assert price.source == PubPriceIndex.Source.DRINK


@pytest.mark.django_db
def test_drink_outlier_keeps_existing_price_index_but_updates_menu(client):
    token = _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    PubCommunityData.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        city="Praha",
        account=account,
        beers=[{"name": "Pilsner Urquell", "price_czk": 40, "volume_ml": 500}],
        beers_updated_at=dj_timezone.now(),
    )
    PubPriceIndex.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        city="Praha",
        price_czk=40,
        volume_ml=500,
        observed_at=dj_timezone.now(),
        source=PubPriceIndex.Source.COMMUNITY,
    )

    with patch("pubs.price_index.logger.warning") as warning:
        resp = client.post(
            "/v1/drinks",
            data=_payload(beer={"name": "Pilsner Urquell", "price_czk": 200, "volume_ml": 500}),
            format="json",
            **_auth(token),
        )

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is True
    assert PubCommunityData.objects.get(cache_key=_KEY).beers == [
        {"name": "Pilsner Urquell", "price_czk": 200, "volume_ml": 500}
    ]
    price = PubPriceIndex.objects.get(cache_key=_KEY)
    assert price.price_czk == 40
    assert price.source == PubPriceIndex.Source.COMMUNITY
    warning.assert_called_once()
    assert "rejected drink outlier" in warning.call_args.args[0]


@pytest.mark.django_db
def test_log_defaults_drank_at_to_now(client):
    token = _register(client)
    payload = _payload()
    payload.pop("drank_at")
    resp = client.post("/v1/drinks", data=payload, format="json", **_auth(token))
    assert resp.status_code == status.HTTP_201_CREATED
    assert DrinkLog.objects.get().drank_at is not None


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("drink_type", "item"),
    [
        ("soft_drink", {"name": "Kofola", "price_czk": 49, "volume_ml": 400}),
        ("shot", {"name": "Slivovice", "price_czk": 65, "volume_ml": 40}),
    ],
)
def test_log_non_beer_stays_private_and_skips_beer_catalog(
    client, drink_type, item
):
    token = _register(client)
    resp = client.post(
        "/v1/drinks",
        data=_payload(drink_type=drink_type, beer=item),
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_201_CREATED, resp.content
    assert resp.json()["menu_updated"] is False
    drink = DrinkLog.objects.get()
    assert drink.drink_type == drink_type
    assert drink.beer_name == item["name"]
    assert drink.volume_ml == item["volume_ml"]
    assert drink.beer_brand is None
    assert drink.beer_brand_key == ""
    assert drink.beer_product is None
    assert PubCommunityData.objects.count() == 0
    assert PubBeerBrand.objects.count() == 0
    assert PubBeerProduct.objects.count() == 0


@pytest.mark.django_db
def test_log_wine_is_private_and_skips_beer_catalog(client):
    token = _register(client)
    item = {"name": "Ryzlink vlašský", "price_czk": 70, "volume_ml": 200}
    resp = client.post(
        "/v1/drinks",
        data=_payload(drink_type="wine", beer=item),
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_201_CREATED, resp.content
    assert resp.json()["menu_updated"] is False
    drink = DrinkLog.objects.get()
    assert drink.drink_type == "wine"
    assert drink.beer_name == item["name"]
    assert drink.volume_ml == item["volume_ml"]
    assert drink.beer_brand is None
    assert drink.beer_brand_key == ""
    assert drink.beer_product is None
    assert PubCommunityData.objects.count() == 0


@pytest.mark.django_db
def test_log_rejects_unknown_type_but_keeps_oversized_shot(client):
    token = _register(client)
    unknown = client.post(
        "/v1/drinks",
        data=_payload(drink_type="cocktail"),
        format="json",
        **_auth(token),
    )
    custom_small_beer = client.post(
        "/v1/drinks",
        data=_payload(client_id="fdb4ab26-7393-4c33-a0bd-2a897d7c5c31", beer={"name": "Pivo", "price_czk": 50, "volume_ml": 40}),
        format="json",
        **_auth(token),
    )
    huge_shot = client.post(
        "/v1/drinks",
        data=_payload(client_id="eac2078a-4567-4fb4-98a5-83cd6b278999", drink_type="shot", beer={"name": "Rum", "price_czk": 50, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )

    assert unknown.status_code == status.HTTP_400_BAD_REQUEST
    assert custom_small_beer.status_code == status.HTTP_201_CREATED
    assert huge_shot.status_code == status.HTTP_201_CREATED
    volumes = dict(DrinkLog.objects.values_list("beer_name", "volume_ml"))
    assert volumes == {"Pivo": 40, "Rum": None}
    assert PubCommunityData.objects.count() == 0


@pytest.mark.django_db
def test_log_appends_new_beer_to_existing_menu(client):
    token = _register(client)
    PubCommunityData.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        beers=[{"name": "Kozel 11", "price_czk": 45, "volume_ml": 330}],
        historical_beers=[
            {"name": "Pilsner Urquell", "price_czk": 58, "volume_ml": 500}
        ],
        hours_json={"mo": [["11:00", "23:00"]]},
        opening_hours_raw="Mo 11:00-23:00",
    )

    resp = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is True

    row = PubCommunityData.objects.get()
    assert row.beers == [
        {"name": "Kozel 11", "price_czk": 45, "volume_ml": 330},
        {"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500},
    ]
    assert row.historical_beers == []


@pytest.mark.django_db
def test_log_normalizes_exact_brand_shorthand_and_indexes_brand(client):
    token = _register(client)
    resp = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Plzeň", "price_czk": 62, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_201_CREATED

    drink = DrinkLog.objects.get()
    assert drink.beer_name == "Pilsner Urquell"
    assert drink.beer_brand_key == "pilsner-urquell"
    assert drink.beer_brand_name == "Pilsner Urquell"
    assert drink.beer_brand is not None
    assert drink.beer_product_key == "pilsner-urquell"
    assert drink.beer_product_name == "Pilsner Urquell"
    assert drink.beer_product is not None

    row = PubCommunityData.objects.get()
    assert row.beers == [{"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500}]

    link = PubBeerBrand.objects.get(cache_key=_KEY)
    assert link.brand_key == "pilsner-urquell"
    assert link.source == PubBeerBrand.Source.DRINK

    product_link = PubBeerProduct.objects.get(cache_key=_KEY)
    assert product_link.product_key == "pilsner-urquell"
    assert product_link.product_name == "Pilsner Urquell"


@pytest.mark.django_db
def test_log_normalizes_product_and_indexes_brand_and_product(client):
    token = _register(client)
    resp = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Kozel 11", "price_czk": 49, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_201_CREATED

    drink = DrinkLog.objects.get()
    assert drink.beer_name == "Velkopopovický Kozel 11°"
    assert drink.beer_brand_key == "velkopopovicky-kozel"
    assert drink.beer_product_key == "velkopopovicky-kozel-11"

    row = PubCommunityData.objects.get()
    assert row.beers == [
        {"name": "Velkopopovický Kozel 11°", "price_czk": 49, "volume_ml": 500}
    ]

    assert PubBeerBrand.objects.get(cache_key=_KEY).brand_key == "velkopopovicky-kozel"
    assert PubBeerProduct.objects.get(cache_key=_KEY).product_key == "velkopopovicky-kozel-11"


@pytest.mark.django_db
def test_log_reuses_catalog_cache_for_drink_and_menu_index(client):
    token = _register(client)

    with CaptureQueriesContext(connection) as queries:
        resp = client.post(
            "/v1/drinks",
            data=_payload(beer={"name": "Plzeň", "price_czk": 62, "volume_ml": 500}),
            format="json",
            **_auth(token),
        )

    assert resp.status_code == status.HTTP_201_CREATED
    assert count_beer_catalog_selects(queries.captured_queries) == (1, 0)
    assert DrinkLog.objects.get().beer_product_key == "pilsner-urquell"
    assert PubBeerProduct.objects.get(cache_key=_KEY).product_key == "pilsner-urquell"


@pytest.mark.django_db
def test_log_updates_price_of_existing_beer_case_insensitive(client):
    token = _register(client)
    PubCommunityData.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        beers=[{"name": "Pilsner Urquell", "price_czk": 55, "volume_ml": 500}],
    )

    resp = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "pilsner urquell", "price_czk": 62, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is True

    row = PubCommunityData.objects.get()
    # Price updated in place; no duplicate entry; original casing preserved.
    assert row.beers == [{"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500}]


@pytest.mark.django_db
def test_log_same_name_different_volume_creates_separate_entry(client):
    token = _register(client)
    PubCommunityData.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        beers=[{"name": "Pilsner Urquell", "price_czk": 38, "volume_ml": 300}],
    )

    resp = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is True

    row = PubCommunityData.objects.get()
    assert row.beers == [
        {"name": "Pilsner Urquell", "price_czk": 38, "volume_ml": 300},
        {"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500},
    ]


@pytest.mark.django_db
def test_log_menu_full_logs_drink_but_does_not_merge(client):
    token = _register(client)
    full_menu = [
        {"name": f"Beer {i}", "price_czk": 40, "volume_ml": 500} for i in range(12)
    ]
    PubCommunityData.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        beers=list(full_menu),
    )

    resp = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is False

    # The drink is still recorded even when the menu is full.
    assert DrinkLog.objects.count() == 1
    row = PubCommunityData.objects.get()
    assert row.beers == full_menu
    assert PubBeerBrand.objects.get(cache_key=_KEY).brand_key == "pilsner-urquell"
    assert PubBeerProduct.objects.get(cache_key=_KEY).product_key == "pilsner-urquell"


@pytest.mark.django_db
def test_log_drink_at_second_pub_in_cell_starts_its_own_menu(client):
    token = _register(client)
    # Different business sharing the same ~38 m geohash cell.
    PubCommunityData.objects.create(
        cache_key=_KEY,
        name="Bistro Veganburger",
        lat=_LAT,
        lng=_LNG,
        beers=[{"name": "Kozel 11", "price_czk": 45, "volume_ml": 330}],
        beers_updated_at=None,
    )

    resp = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is True

    assert DrinkLog.objects.count() == 1
    other = PubCommunityData.objects.get(name="Bistro Veganburger")
    assert other.beers == [{"name": "Kozel 11", "price_czk": 45, "volume_ml": 330}]
    own = PubCommunityData.objects.get(name=_NAME)
    assert own.cache_key == _KEY
    assert own.beers == [{"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500}]


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_log_idempotent_replay_returns_duplicate_and_no_double_merge(client):
    token = _register(client)
    first = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert first.status_code == status.HTTP_201_CREATED
    assert first.json()["duplicate"] is False

    # Replay the same client_id with a DIFFERENT price — must be a no-op (the
    # original drink is returned, no second log row, no second merge).
    second = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Pilsner Urquell", "price_czk": 99, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )
    assert second.status_code == status.HTTP_200_OK
    assert second.json() == {
        "accepted": True,
        "duplicate": True,
        "limited": False,
        "cache_key": _KEY,
        "place_context": "pub",
        "serving_type": "unknown",
        "menu_updated": False,
        "pivar": {
            "xp": 75,
            "level": 1,
            "title": "Zelenáč",
            "xp_into_level": 75,
            "xp_for_next_level": 150,
            "xp_awarded": 0,
        },
    }

    assert DrinkLog.objects.count() == 1
    row = PubCommunityData.objects.get()
    # Price NOT updated by the replay — still the first value.
    assert row.beers == [{"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500}]
    # Exactly one drink stored with the original price.
    assert DrinkLog.objects.get().price_czk == 62


@pytest.mark.django_db
def test_non_pub_drink_without_pub_identity_or_price_is_private(client):
    token = _register(client)
    response = client.post(
        "/v1/drinks", data=_non_pub_payload(), format="json", **_auth(token)
    )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert response.json() == {
        "accepted": True,
        "duplicate": False,
        "limited": False,
        "cache_key": None,
        "place_context": "private",
        "serving_type": "bottle",
        "menu_updated": False,
        "pivar": {
            "xp": 60,
            "level": 1,
            "title": "Zelenáč",
            "xp_into_level": 60,
            "xp_for_next_level": 150,
            "xp_awarded": 60,
        },
    }
    drink = DrinkLog.objects.get()
    assert (drink.cache_key, drink.name, drink.lat, drink.lng) == (None, "", None, None)
    assert drink.city == ""
    assert drink.external_id == ""
    assert drink.price_czk is None
    assert drink.place_context == DrinkLog.PlaceContext.PRIVATE
    assert drink.serving_type == DrinkLog.ServingType.BOTTLE
    assert PubCommunityData.objects.count() == 0
    assert PubBeerBrand.objects.count() == 0
    assert PubBeerProduct.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "U někoho doma"),
        ("lat", 50.08),
        ("lng", 14.45),
        ("city", "Praha"),
        ("external_id", "private:home"),
    ],
)
def test_non_pub_drink_rejects_every_pub_identity_field(client, field, value):
    token = _register(client)
    payload = _non_pub_payload()
    payload[field] = value

    response = client.post("/v1/drinks", data=payload, format="json", **_auth(token))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert field in response.json()
    assert DrinkLog.objects.count() == 0


@pytest.mark.django_db
def test_pub_accepts_serving_type_with_or_without_price(client):
    token = _register(client)
    missing_price = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Pilsner", "serving_type": "can"}),
        format="json",
        **_auth(token),
    )
    accepted = client.post(
        "/v1/drinks",
        data=_payload(
            client_id="d70ad4e1-df32-41cd-b3a4-9ac08e64d124",
            beer={"name": "Pilsner", "price_czk": 62, "serving_type": "can"},
        ),
        format="json",
        **_auth(token),
    )

    assert missing_price.status_code == status.HTTP_201_CREATED
    assert missing_price.json()["menu_updated"] is False
    assert accepted.status_code == status.HTTP_201_CREATED
    assert DrinkLog.objects.count() == 2
    assert not DrinkLog.objects.exclude(serving_type=DrinkLog.ServingType.CAN).exists()


@pytest.mark.django_db
def test_non_pub_replay_is_idempotent(client):
    token = _register(client)
    first = client.post("/v1/drinks", data=_non_pub_payload(), format="json", **_auth(token))
    second = client.post("/v1/drinks", data=_non_pub_payload(), format="json", **_auth(token))

    assert first.status_code == status.HTTP_201_CREATED
    assert second.status_code == status.HTTP_200_OK
    assert second.json()["duplicate"] is True
    assert second.json()["cache_key"] is None
    assert second.json()["place_context"] == "private"
    assert second.json()["serving_type"] == "bottle"
    assert DrinkLog.objects.count() == 1


@pytest.mark.django_db
def test_log_concurrent_first_drink_race_still_merges(client, monkeypatch):
    """Concurrent first-drink for a brand-new cell must merge, not 500.

    Simulate the race: this request observes no community row, but by the time it
    calls create() a concurrent POST (same name) has already inserted the row, so
    create() raises IntegrityError (cache_key is unique). The view must catch it,
    re-fetch the winner's row, and fall through to the names_match + merge path —
    appending this beer instead of returning a 500 and silently dropping it.
    """
    from django.db import IntegrityError

    token = _register(client)
    real_create = PubCommunityData.objects.create
    real_select_for_update = PubCommunityData.objects.select_for_update
    state = {"raced": False, "winner_inserted": False}

    def racing_create(*args, **kwargs):
        if not state["raced"]:
            state["raced"] = True
            raise IntegrityError("duplicate key value violates unique constraint")
        return real_create(*args, **kwargs)

    def racing_select_for_update(*args, **kwargs):
        qs = real_select_for_update(*args, **kwargs)
        if state["raced"] and not state["winner_inserted"]:
            state["winner_inserted"] = True
            # The "winner" lands after our failed INSERT savepoint has rolled back,
            # matching the real concurrent-transaction shape this test exercises.
            real_create(
                cache_key=_KEY,
                name=_NAME,
                lat=_LAT,
                lng=_LNG,
                beers=[{"name": "Kozel 11", "price_czk": 45, "volume_ml": 330}],
            )
        return qs

    monkeypatch.setattr(PubCommunityData.objects, "create", racing_create)
    monkeypatch.setattr(PubCommunityData.objects, "select_for_update", racing_select_for_update)

    resp = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is True

    # The drink is logged AND its beer merged into the winner's row (not lost).
    assert DrinkLog.objects.count() == 1
    row = PubCommunityData.objects.get()
    assert row.beers == [
        {"name": "Kozel 11", "price_czk": 45, "volume_ml": 330},
        {"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500},
    ]


@pytest.mark.django_db
def test_log_rolls_back_drink_when_menu_merge_fails(client, monkeypatch):
    """DrinkLog and the community-menu merge must commit or fail together."""
    token = _register(client)

    def failing_merge(cache_key, data, beer, account):  # noqa: ARG001
        raise RuntimeError("merge failed")

    monkeypatch.setattr(DrinksView, "_merge_into_community", staticmethod(failing_merge))

    resp = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert resp.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert DrinkLog.objects.count() == 0
    assert PubCommunityData.objects.count() == 0


@pytest.mark.django_db
def test_log_hours_never_modified_on_merge(client):
    token = _register(client)
    PubCommunityData.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        beers=[],
        hours_json={"mo": [["10:00", "22:00"]], "tu": []},
        opening_hours_raw="Mo 10:00-22:00",
        hours_updated_at=None,
    )
    before = PubCommunityData.objects.get()
    hours_before = before.hours_json
    raw_before = before.opening_hours_raw

    resp = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert resp.status_code == status.HTTP_201_CREATED

    row = PubCommunityData.objects.get()
    assert row.hours_json == hours_before
    assert row.opening_hours_raw == raw_before


# ---------------------------------------------------------------------------
# Throttle scope existence
# ---------------------------------------------------------------------------


def test_drinks_throttle_scope_configured(settings):
    assert "drinks" in settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]


@pytest.mark.django_db
def test_drinks_endpoint_is_throttled(client, monkeypatch):
    """A burst of drinks beyond the per-IP rate is rejected with 429.

    The rate is monkeypatched rather than set via @override_settings because DRF
    binds SimpleRateThrottle.THROTTLE_RATES at import time, so override_settings
    does NOT affect it (a well-known DRF testing gotcha).

    Each POST uses a distinct client_id so the idempotent-replay 200 path never
    masks the throttle; the throttle must fire on the over-limit request before
    the view body runs.
    """
    # Register BEFORE narrowing the rates: AccountView is itself throttled
    # (scope "account"), so the patched table must keep that scope set or the
    # registration call 500s with "No default throttle rate set for 'account'".
    token = _register(client)
    rates = dict(ScopedRateThrottle.THROTTLE_RATES)
    rates["drinks"] = "3/min"
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", rates)

    for i in range(3):
        resp = client.post(
            "/v1/drinks",
            data=_payload(client_id=f"00000000-0000-4000-8000-00000000000{i}"),
            format="json",
            **_auth(token),
        )
        assert resp.status_code == status.HTTP_201_CREATED

    throttled = client.post(
        "/v1/drinks",
        data=_payload(client_id="00000000-0000-4000-8000-000000000009"),
        format="json",
        **_auth(token),
    )
    assert throttled.status_code == status.HTTP_429_TOO_MANY_REQUESTS


# ---------------------------------------------------------------------------
# DELETE /v1/drinks/<client_id> — per-user drink removal (in-app minus button)
# ---------------------------------------------------------------------------

_OTHER_DEVICE_ID = "11112222-3333-4444-5555-666677778888"


@pytest.mark.django_db
def test_delete_removes_logged_drink(client):
    token = _register(client)
    created = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert created.status_code == status.HTTP_201_CREATED
    assert DrinkLog.objects.count() == 1

    resp = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token))
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"deleted": True}
    assert DrinkLog.objects.filter(client_id=_CLIENT_ID).count() == 0
    assert OfflineMutationTombstone.objects.filter(
        resource=OfflineMutationTombstone.Resource.DRINK,
        client_id=_CLIENT_ID,
    ).exists()


@pytest.mark.django_db
def test_delete_unknown_client_id_is_idempotent_success(client):
    token = _register(client)
    resp = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token))
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"deleted": False}
    assert OfflineMutationTombstone.objects.filter(
        resource=OfflineMutationTombstone.Resource.DRINK,
        client_id=_CLIENT_ID,
    ).exists()


@pytest.mark.django_db
def test_stale_post_after_delete_is_successful_remove_wins_noop(client):
    token = _register(client)
    created = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert created.status_code == status.HTTP_201_CREATED
    menu_before = PubCommunityData.objects.get(cache_key=_KEY).beers

    deleted = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token))
    assert deleted.json() == {"deleted": True}
    stale = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))

    assert stale.status_code == status.HTTP_200_OK
    assert stale.json()["accepted"] is True
    assert stale.json()["duplicate"] is True
    assert stale.json()["removed"] is True
    assert stale.json()["menu_updated"] is False
    assert DrinkLog.objects.filter(client_id=_CLIENT_ID).count() == 0
    assert PubCommunityData.objects.get(cache_key=_KEY).beers == menu_before


@pytest.mark.django_db
def test_delete_before_first_post_is_remove_wins(client):
    token = _register(client)
    deleted = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token))
    assert deleted.json() == {"deleted": False}

    delayed = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert delayed.status_code == status.HTTP_200_OK
    assert delayed.json()["removed"] is True
    assert DrinkLog.objects.count() == 0
    assert PubCommunityData.objects.count() == 0


@pytest.mark.django_db
def test_delete_same_drink_twice_second_is_false(client):
    token = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))

    first = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token))
    assert first.status_code == status.HTTP_200_OK
    assert first.json() == {"deleted": True}

    second = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token))
    assert second.status_code == status.HTTP_200_OK
    assert second.json() == {"deleted": False}


@pytest.mark.django_db
def test_delete_requires_account_token(client):
    resp = client.delete(f"/v1/drinks/{_CLIENT_ID}")
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_delete_cannot_remove_another_accounts_drink(client):
    # Account A logs a drink.
    token_a = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token_a))
    assert DrinkLog.objects.filter(client_id=_CLIENT_ID).count() == 1

    # Account B (different device) tries to delete A's client_id → matches nothing.
    token_b = _register(client, device_id=_OTHER_DEVICE_ID)
    resp = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token_b))
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"deleted": False}

    # A's drink still exists.
    assert DrinkLog.objects.filter(
        account=Account.objects.get(device_id=_DEVICE_ID), client_id=_CLIENT_ID
    ).count() == 1


@pytest.mark.django_db
def test_delete_does_not_change_community_menu(client):
    token = _register(client)
    created = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert created.status_code == status.HTTP_201_CREATED

    # Capture the community menu the drink merged into.
    row_before = PubCommunityData.objects.get(cache_key=_KEY)
    beers_before = row_before.beers
    assert beers_before == [{"name": "Pilsner Urquell", "price_czk": 62, "volume_ml": 500}]

    resp = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token))
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"deleted": True}

    # The drink is gone, but the community row + its beers are unchanged.
    assert DrinkLog.objects.filter(client_id=_CLIENT_ID).count() == 0
    row_after = PubCommunityData.objects.get(cache_key=_KEY)
    assert row_after.pk == row_before.pk
    assert row_after.beers == beers_before


# PATCH /v1/drinks/<client_id> — private beer-name typo fix
# ---------------------------------------------------------


@pytest.mark.django_db
def test_non_pub_drink_can_be_patched_and_deleted(client):
    token = _register(client)
    created = client.post(
        "/v1/drinks",
        data=_non_pub_payload(beer={"name": "Plzeň", "serving_type": "can"}),
        format="json",
        **_auth(token),
    )
    assert created.status_code == status.HTTP_201_CREATED

    patched = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Pilsner Urquell"},
        format="json",
        **_auth(token),
    )
    assert patched.status_code == status.HTTP_200_OK
    drink = DrinkLog.objects.get(client_id=_CLIENT_ID)
    assert drink.beer_name == "Pilsner Urquell"
    assert drink.cache_key is None
    assert PubBeerBrand.objects.count() == 0
    assert PubBeerProduct.objects.count() == 0

    deleted = client.delete(f"/v1/drinks/{_CLIENT_ID}", **_auth(token))
    assert deleted.status_code == status.HTTP_200_OK
    assert deleted.json()["deleted"] is True
    assert DrinkLog.objects.count() == 0


@pytest.mark.django_db
def test_patch_updates_logged_drink_beer_name(client):
    token = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    assert PubBeerBrand.objects.get(cache_key=_KEY, brand_key="pilsner-urquell").active is True
    assert PubBeerProduct.objects.get(cache_key=_KEY, product_key="pilsner-urquell").active is True

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Velkopopovický Kozel 11°"},
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"updated": True}
    drink = DrinkLog.objects.get(client_id=_CLIENT_ID)
    assert drink.beer_name == "Velkopopovický Kozel 11°"
    assert drink.beer_brand_name == "Velkopopovický Kozel"
    assert drink.beer_product_name == "Velkopopovický Kozel 11°"
    # PATCH is private and does not rewrite the community menu, so the original
    # public Pilsner signal remains. The corrected private brand is added too.
    assert PubBeerBrand.objects.get(cache_key=_KEY, brand_key="pilsner-urquell").active is True
    assert PubBeerProduct.objects.get(cache_key=_KEY, product_key="pilsner-urquell").active is True
    assert PubBeerBrand.objects.get(cache_key=_KEY, brand_key="velkopopovicky-kozel").active is True
    assert (
        PubBeerProduct.objects.get(cache_key=_KEY, product_key="velkopopovicky-kozel-11").active
        is True
    )


@pytest.mark.django_db
def test_patch_updates_full_private_drink_details(client):
    token = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={
            "beer_name": "Ryzlink",
            "drink_type": "wine",
            "price_czk": 85,
            "volume_ml": 200,
        },
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_200_OK
    drink = DrinkLog.objects.get(client_id=_CLIENT_ID)
    assert (drink.beer_name, drink.drink_type, drink.price_czk, drink.volume_ml) == (
        "Ryzlink", "wine", 85, 200,
    )
    assert drink.beer_brand_key == ""
    assert drink.beer_product_key == ""


@pytest.mark.django_db
def test_patch_can_clear_optional_price_and_volume(client):
    token = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"price_czk": None, "volume_ml": None},
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_200_OK
    drink = DrinkLog.objects.get(client_id=_CLIENT_ID)
    assert (drink.price_czk, drink.volume_ml) == (None, None)


@pytest.mark.django_db
def test_patch_reuses_catalog_cache_for_private_and_community_signals(client):
    token = _register(client)
    created = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Plzeň", "price_czk": 62, "volume_ml": 500}),
        format="json",
        **_auth(token),
    )
    assert created.status_code == status.HTTP_201_CREATED

    with CaptureQueriesContext(connection) as queries:
        resp = client.patch(
            f"/v1/drinks/{_CLIENT_ID}",
            data={"beer_name": "Kozel 11"},
            format="json",
            **_auth(token),
        )

    assert resp.status_code == status.HTTP_200_OK
    assert count_beer_catalog_selects(queries.captured_queries) == (1, 0)
    assert DrinkLog.objects.get().beer_product_key == "velkopopovicky-kozel-11"


@pytest.mark.django_db
def test_patch_deactivates_old_private_brand_signal_without_community_menu(client):
    token = _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    old_brand = BeerBrand.objects.get(key="pilsner-urquell")
    DrinkLog.objects.create(
        account=account,
        client_id=_CLIENT_ID,
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        city="Praha",
        external_id="mapy:50.08755,14.42141",
        beer_name="Pilsner Urquell",
        beer_brand=old_brand,
        beer_brand_key=old_brand.key,
        beer_brand_name=old_brand.name,
        price_czk=62,
        volume_ml=500,
        drank_at=dj_timezone.now(),
    )
    PubBeerBrand.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        city="Praha",
        external_id="mapy:50.08755,14.42141",
        brand=old_brand,
        brand_key=old_brand.key,
        brand_name=old_brand.name,
        source=PubBeerBrand.Source.DRINK,
        active=True,
        account=account,
    )

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Velkopopovický Kozel 11°"},
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_200_OK
    assert PubBeerBrand.objects.get(cache_key=_KEY, brand_key="pilsner-urquell").active is False
    assert PubBeerBrand.objects.get(cache_key=_KEY, brand_key="velkopopovicky-kozel").active is True


@pytest.mark.django_db
def test_patch_unknown_client_id_is_idempotent_success(client):
    token = _register(client)
    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Kozel"},
        format="json",
        **_auth(token),
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"updated": False}


@pytest.mark.django_db
def test_patch_rejects_empty_beer_name(client):
    token = _register(client)
    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "   "},
        format="json",
        **_auth(token),
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_patch_requires_account_token(client):
    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Kozel"},
        format="json",
    )
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
def test_patch_cannot_update_another_accounts_drink(client):
    token_a = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token_a))

    token_b = _register(client, device_id=_OTHER_DEVICE_ID)
    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Kozel"},
        format="json",
        **_auth(token_b),
    )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"updated": False}
    assert DrinkLog.objects.get(client_id=_CLIENT_ID).beer_name == "Pilsner Urquell"


@pytest.mark.django_db
def test_patch_does_not_change_community_menu(client):
    token = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    menu_at_b = client.post(
        "/v1/drinks",
        data=_payload(
            client_id=str(uuid.uuid4()),
            **_PUB_B,
            beer={"name": "Pilsner Urquell", "price_czk": 55, "volume_ml": 500},
        ),
        format="json",
        **_auth(token),
    )
    assert menu_at_b.status_code == status.HTTP_201_CREATED
    public_before = _public_menu_state()
    assert {row["cache_key"] for row in public_before[0]} == {_KEY, _KEY_B}

    moved = client.patch(
        f"/v1/drinks/{_CLIENT_ID}", data=_move_body(), format="json", **_auth(token)
    )
    renamed = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Kozel"},
        format="json",
        **_auth(token),
    )

    assert moved.status_code == status.HTTP_200_OK
    assert renamed.status_code == status.HTTP_200_OK
    assert DrinkLog.objects.get(client_id=_CLIENT_ID).cache_key == _KEY_B
    assert _public_menu_state() == public_before
    assert PubCommunityData.objects.get(cache_key=_KEY_B).beers == [
        {"name": "Pilsner Urquell", "price_czk": 55, "volume_ml": 500}
    ]


_PUB_B = {"name": "Lokál Dlouhá", "lat": 50.0905, "lng": 14.4268}
_KEY_B = geohash8(_PUB_B["lat"], _PUB_B["lng"])
_MOVED_AT = _DRANK_AT - timedelta(hours=2)


def _move_body(**overrides):
    body = {
        **_PUB_B,
        "city": "Praha 1",
        "external_id": "google:ChIJ-lokal",
        "drank_at": _MOVED_AT.isoformat(),
    }
    body.update(overrides)
    return body


def _row_state():
    return DrinkLog.objects.values(
        "cache_key", "name", "lat", "lng", "city", "external_id", "drank_at",
        "beer_name", "price_czk", "volume_ml", "serving_type", "drink_type",
        "is_suspect", "suspect_reason", "party_evening_id", "xp_awarded",
    ).get(client_id=_CLIENT_ID)


def _index_state():
    return (
        list(PubBeerBrand.objects.order_by("pk").values()),
        list(PubBeerProduct.objects.order_by("pk").values()),
    )


def _public_menu_state():
    return (
        list(PubCommunityData.objects.order_by("pk").values()),
        list(PubPriceIndex.objects.order_by("pk").values()),
    )


@pytest.mark.django_db
def test_log_keeps_a_past_drank_at(client):
    token = _register(client)
    past = _DRANK_AT - timedelta(days=3)

    resp = client.post(
        "/v1/drinks", data=_payload(drank_at=past.isoformat()), format="json", **_auth(token)
    )

    assert resp.status_code == status.HTTP_201_CREATED
    assert DrinkLog.objects.get().drank_at == past
    assert client.get("/v1/drinks", **_auth(token)).json()["drinks"][0]["drank_at"] == past.isoformat()


@pytest.mark.django_db
def test_patch_moves_drink_to_the_canonical_pub_and_a_new_time(client):
    token = _register(client)
    assert client.post("/v1/drinks", data=_payload(), format="json", **_auth(token)).status_code == 201
    canonical = CanonicalPub.objects.create(
        cache_key=geohash8(50.0911, 14.4301), name="Lokál Dlouhá (Staré Město)",
        lat=50.0911, lng=14.4301, city="Praha", external_id="mapy:canonical",
    )
    PubAlias.objects.create(
        canonical_pub=canonical, cache_key=_KEY_B, name=_PUB_B["name"],
        lat=_PUB_B["lat"], lng=_PUB_B["lng"],
    )
    DrinkLog.objects.update(updated_at=dj_timezone.now() - timedelta(hours=1))
    since = client.get("/v1/drinks?since=", **_auth(token)).json()["next_since"]
    assert client.get(f"/v1/drinks?since={since}", **_auth(token)).json()["drinks"] == []

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}", data=_move_body(), format="json", **_auth(token)
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    assert resp.json() == {"updated": True}
    drink = DrinkLog.objects.get()
    assert (drink.cache_key, drink.name, drink.lat, drink.lng, drink.city, drink.external_id) == (
        canonical.cache_key, _PUB_B["name"], _PUB_B["lat"], _PUB_B["lng"], "Praha 1", "google:ChIJ-lokal",
    )
    assert drink.drank_at == _MOVED_AT
    changed = client.get(f"/v1/drinks?since={since}", **_auth(token)).json()["drinks"]
    assert [
        (item["client_id"], item["cache_key"], item["name"], item["drank_at"]) for item in changed
    ] == [(_CLIENT_ID, canonical.cache_key, _PUB_B["name"], _MOVED_AT.isoformat())]
    indexed = PubBeerBrand.objects.get(cache_key=canonical.cache_key, brand_key="pilsner-urquell")
    assert (indexed.name, indexed.active) == (canonical.name, True)


@pytest.mark.django_db
@pytest.mark.parametrize("body", [
    {"beer_name": "Kozel 11"},
    {"beer_name": "Kozel 11", "price_czk": 55},
    {"beer_name": "Kozel 11", "price_czk": None},
    {"drink_type": "beer", "price_czk": 70, "volume_ml": 400, "serving_type": "draft"},
])
def test_released_patch_bodies_answer_as_before_and_keep_pub_and_time(client, body):
    token = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    place_and_time = ("cache_key", "name", "lat", "lng", "city", "external_id", "drank_at", "is_suspect")
    before = {field: _row_state()[field] for field in place_and_time}

    resp = client.patch(f"/v1/drinks/{_CLIENT_ID}", data=body, format="json", **_auth(token))

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"updated": True}
    assert {field: _row_state()[field] for field in place_and_time} == before


@pytest.mark.django_db
def test_resent_move_gives_the_same_state_without_repeating_index_side_effects(client):
    token = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))

    first = client.patch(
        f"/v1/drinks/{_CLIENT_ID}", data=_move_body(), format="json", **_auth(token)
    )
    row_after_first = _row_state()
    indexes_after_first = _index_state()
    public_after_first = _public_menu_state()
    second = client.patch(
        f"/v1/drinks/{_CLIENT_ID}", data=_move_body(), format="json", **_auth(token)
    )

    assert first.json() == second.json() == {"updated": True}
    assert PubBeerBrand.objects.get(cache_key=_KEY_B, brand_key="pilsner-urquell").active is True
    assert _row_state() == row_after_first
    assert _index_state() == indexes_after_first
    assert _public_menu_state() == public_after_first


@pytest.mark.django_db
@pytest.mark.parametrize("consent", ["legacy_no_header", "current_header_not_accepted"])
def test_patch_move_takes_the_brand_index_along_only_with_consent(client, consent):
    token = _register(client)
    _seed_indexed_pub_drink(Account.objects.get(device_id=_DEVICE_ID))
    headers = _ugc() if consent == "current_header_not_accepted" else {}

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}", data=_move_body(), format="json", **_auth(token), **headers
    )

    assert resp.status_code == status.HTTP_200_OK
    assert DrinkLog.objects.get().cache_key == _KEY_B
    old_pub = PubBeerBrand.objects.get(cache_key=_KEY, brand_key="pilsner-urquell")
    if consent == "legacy_no_header":
        assert old_pub.active is False
        assert PubBeerBrand.objects.get(cache_key=_KEY_B, brand_key="pilsner-urquell").active is True
    else:
        assert old_pub.active is True
        assert not PubBeerBrand.objects.filter(cache_key=_KEY_B).exists()


@pytest.mark.django_db
def test_patch_rejects_a_pub_move_of_a_drink_outside_a_pub(client):
    token = _register(client)
    client.post("/v1/drinks", data=_non_pub_payload(), format="json", **_auth(token))
    before = _row_state()

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}", data=_move_body(), format="json", **_auth(token)
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert set(resp.json()) == {"name", "lat", "lng", "city", "external_id"}
    assert _row_state() == before


@pytest.mark.django_db
@pytest.mark.parametrize("body", [
    {},
    {"name": _PUB_B["name"]},
    {"lat": 50.09, "lng": 14.42},
    {"city": "Praha"},
    {"external_id": "local:123"},
    {**_PUB_B, "lat": 91},
    {**_PUB_B, "lng": -181},
    {**_PUB_B, "name": "   "},
    {**_PUB_B, "external_id": "x" * 129},
    {"drank_at": None},
    {"drank_at": "yesterday"},
])
def test_patch_rejects_incomplete_or_invalid_moves(client, body):
    token = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))
    before = _row_state()

    resp = client.patch(f"/v1/drinks/{_CLIENT_ID}", data=body, format="json", **_auth(token))

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert _row_state() == before


@pytest.mark.django_db
def test_patch_move_cannot_touch_another_accounts_drink(client):
    token_a = _register(client)
    client.post("/v1/drinks", data=_payload(), format="json", **_auth(token_a))
    before = _row_state()
    token_b = _register(client, device_id=_OTHER_DEVICE_ID)

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}", data=_move_body(), format="json", **_auth(token_b)
    )

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"updated": False}
    assert _row_state() == before


@pytest.mark.django_db
def test_get_supports_additive_cursor_pagination(client):
    token = _register(client)
    for index in range(3):
        response = client.post(
            "/v1/drinks",
            data=_payload(client_id=f"00000000-0000-4000-8000-00000000001{index}"),
            format="json",
            **_auth(token),
        )
        assert response.status_code == status.HTTP_201_CREATED

    first = client.get("/v1/drinks?limit=2", **_auth(token))
    assert first.status_code == status.HTTP_200_OK
    assert len(first.json()["drinks"]) == 2
    assert first.json()["truncated"] is True

    second = client.get(
        f"/v1/drinks?limit=2&cursor={first.json()['next_cursor']}",
        **_auth(token),
    )
    assert second.status_code == status.HTTP_200_OK
    assert len(second.json()["drinks"]) == 1
    assert second.json()["truncated"] is False


# ---------------------------------------------------------------------------
# UGC consent — the private drink log is core, public side effects are gated.
# A current policy header without a matching stored acceptance must never 428
# (offline drink logging is the product), but it must not publish either.
# ---------------------------------------------------------------------------


def _ugc(version: str | None = settings.UGC_POLICY_VERSION) -> dict[str, str]:
    if version is None:
        return {}
    return {f"HTTP_{UGC_POLICY_HEADER.replace('-', '_').upper()}": version}


def _accept_ugc(account: Account) -> None:
    account.ugc_terms_version = settings.UGC_POLICY_VERSION
    account.ugc_terms_accepted_at = dj_timezone.now()
    account.save(update_fields=["ugc_terms_version", "ugc_terms_accepted_at"])


def _seed_indexed_pub_drink(account: Account) -> None:
    """A pub beer DrinkLog plus its active public brand index, no community row."""
    brand = BeerBrand.objects.get(key="pilsner-urquell")
    DrinkLog.objects.create(
        account=account,
        client_id=_CLIENT_ID,
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        city="Praha",
        external_id="mapy:50.08755,14.42141",
        place_context=DrinkLog.PlaceContext.PUB,
        drink_type=DrinkLog.DrinkType.BEER,
        beer_name="Pilsner Urquell",
        beer_brand=brand,
        beer_brand_key=brand.key,
        beer_brand_name=brand.name,
        price_czk=62,
        volume_ml=500,
        drank_at=dj_timezone.now(),
    )
    PubBeerBrand.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        city="Praha",
        external_id="mapy:50.08755,14.42141",
        brand=brand,
        brand_key=brand.key,
        brand_name=brand.name,
        source=PubBeerBrand.Source.DRINK,
        active=True,
        account=account,
    )


@pytest.mark.django_db
def test_log_pub_beer_with_current_header_and_no_acceptance_stays_private(client):
    token = _register(client)
    assert Account.objects.get(device_id=_DEVICE_ID).ugc_terms_accepted_at is None

    resp = client.post(
        "/v1/drinks", data=_payload(), format="json", **_auth(token), **_ugc()
    )

    assert resp.status_code == status.HTTP_201_CREATED, resp.content
    body = resp.json()
    assert body["accepted"] is True
    assert body["menu_updated"] is False
    # The private diary row is core and persists without any acceptance.
    assert DrinkLog.objects.count() == 1
    # No public side effect may appear.
    assert PubCommunityData.objects.count() == 0
    assert PubBeerBrand.objects.count() == 0
    assert PubBeerProduct.objects.count() == 0
    assert PubPriceIndex.objects.count() == 0


@pytest.mark.django_db
def test_log_pub_beer_without_consent_leaves_existing_community_row_untouched(client):
    other = Account.objects.create(device_id=_OTHER_DEVICE_ID)
    row = PubCommunityData.objects.create(
        cache_key=_KEY,
        name=_NAME,
        lat=_LAT,
        lng=_LNG,
        city="Praha",
        account=other,
        beers=[{"name": "Kozel 11", "price_czk": 45, "volume_ml": 330}],
        beers_updated_at=dj_timezone.now(),
    )
    token = _register(client)

    resp = client.post(
        "/v1/drinks", data=_payload(), format="json", **_auth(token), **_ugc()
    )

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is False
    row.refresh_from_db()
    # Menu and the most-recent-contributor pointer stay with the original author.
    assert row.beers == [{"name": "Kozel 11", "price_czk": 45, "volume_ml": 330}]
    assert row.account == other
    assert PubBeerBrand.objects.count() == 0
    assert PubBeerProduct.objects.count() == 0
    assert PubPriceIndex.objects.count() == 0


@pytest.mark.django_db
def test_accepted_account_with_current_header_still_publishes_pub_beer(client):
    token = _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    _accept_ugc(account)

    resp = client.post(
        "/v1/drinks", data=_payload(), format="json", **_auth(token), **_ugc()
    )

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is True
    assert DrinkLog.objects.count() == 1
    row = PubCommunityData.objects.get(cache_key=_KEY)
    assert row.account == account
    assert PubBeerBrand.objects.get(cache_key=_KEY).brand_key == "pilsner-urquell"
    assert PubBeerProduct.objects.get(cache_key=_KEY).product_key == "pilsner-urquell"
    assert PubPriceIndex.objects.filter(cache_key=_KEY).exists()


@pytest.mark.django_db
def test_legacy_log_without_policy_header_still_publishes_pub_beer(client):
    token = _register(client)
    assert Account.objects.get(device_id=_DEVICE_ID).ugc_terms_accepted_at is None

    resp = client.post("/v1/drinks", data=_payload(), format="json", **_auth(token))

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is True
    assert PubCommunityData.objects.get(cache_key=_KEY).beers != []
    assert PubBeerBrand.objects.get(cache_key=_KEY).brand_key == "pilsner-urquell"
    assert PubPriceIndex.objects.filter(cache_key=_KEY).exists()


@pytest.mark.django_db
def test_duplicate_post_without_acceptance_stays_idempotent_and_side_effect_free(client):
    token = _register(client)
    first = client.post(
        "/v1/drinks", data=_payload(), format="json", **_auth(token), **_ugc()
    )
    second = client.post(
        "/v1/drinks", data=_payload(), format="json", **_auth(token), **_ugc()
    )

    assert first.status_code == status.HTTP_201_CREATED
    assert second.status_code == status.HTTP_200_OK
    assert second.json()["duplicate"] is True
    assert second.json()["menu_updated"] is False
    assert DrinkLog.objects.count() == 1
    assert PubCommunityData.objects.count() == 0
    assert PubBeerBrand.objects.count() == 0
    assert PubBeerProduct.objects.count() == 0
    assert PubPriceIndex.objects.count() == 0


@pytest.mark.django_db
def test_patch_with_current_header_and_no_acceptance_updates_private_fields_only(client):
    token = _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    _seed_indexed_pub_drink(account)

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Velkopopovický Kozel 11°"},
        format="json",
        **_auth(token),
        **_ugc(),
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    assert resp.json() == {"updated": True}
    # The private row follows the correction…
    drink = DrinkLog.objects.get(client_id=_CLIENT_ID)
    assert drink.beer_name == "Velkopopovický Kozel 11°"
    assert drink.beer_brand_key == "velkopopovicky-kozel"
    # …but neither a new public index nor a deactivation may happen.
    assert PubBeerBrand.objects.count() == 1
    assert PubBeerBrand.objects.get(cache_key=_KEY, brand_key="pilsner-urquell").active is True
    assert PubBeerProduct.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("scenario", ["accepted_current_header", "legacy_no_header"])
def test_patch_pub_drink_still_updates_public_indexes(scenario, client):
    token = _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    if scenario == "accepted_current_header":
        _accept_ugc(account)
        extra_headers = _ugc()
    else:
        extra_headers = {}
    _seed_indexed_pub_drink(account)

    resp = client.patch(
        f"/v1/drinks/{_CLIENT_ID}",
        data={"beer_name": "Velkopopovický Kozel 11°"},
        format="json",
        **_auth(token),
        **extra_headers,
    )

    assert resp.status_code == status.HTTP_200_OK
    assert PubBeerBrand.objects.get(
        cache_key=_KEY, brand_key="velkopopovicky-kozel"
    ).active is True
    assert (
        PubBeerProduct.objects.get(cache_key=_KEY, product_key="velkopopovicky-kozel-11")
    )
    assert PubBeerBrand.objects.get(cache_key=_KEY, brand_key="pilsner-urquell").active is False


@pytest.mark.django_db
def test_custom_beer_volume_stays_private_and_skips_community_menu(client):
    token = _register(client)
    resp = client.post(
        "/v1/drinks",
        data=_payload(beer={"name": "Speciál ze spilky", "price_czk": 72, "volume_ml": 450}),
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["menu_updated"] is False
    drink = DrinkLog.objects.get()
    assert drink.volume_ml == 450
    assert drink.beer_name == "Speciál ze spilky"
    assert PubCommunityData.objects.count() == 0
    assert PubBeerBrand.objects.count() == 0
    assert PubPriceIndex.objects.count() == 0


@pytest.mark.django_db
def test_optional_evening_client_id_round_trips(client):
    token = _register(client)
    evening_id = "9277be1d-cd42-4dd0-af57-1414e1c96eb6"
    created = client.post(
        "/v1/drinks",
        data=_payload(evening_client_id=evening_id),
        format="json",
        **_auth(token),
    )
    assert created.status_code == status.HTTP_201_CREATED
    assert str(DrinkLog.objects.get().evening_client_id) == evening_id

    response = client.get("/v1/drinks", **_auth(token))
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["drinks"][0]["evening_client_id"] == evening_id


# ---------------------------------------------------------------------------
# Happy path + community-menu merge
# ---------------------------------------------------------------------------
