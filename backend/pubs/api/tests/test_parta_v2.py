"""New-look Parta: plans v2, plan detail, reminders, pings, home evenings.

What hurts most if it breaks, first: a released client's plan payload must keep
working and keep its one-plan meaning; a home address must never leak beyond
the invitees; then the new flows themselves.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from pubs import accounts
from pubs.api.parta_views import home_presence_slice
from pubs.models import (
    Account,
    BeerBrand,
    BeerProduct,
    BeerStyleVote,
    DrinkLog,
    FriendBlock,
    FriendHomeCheckin,
    FriendNotification,
    FriendPubActivity,
    Friendship,
    PubVisit,
)

LAT, LNG = 50.0876, 14.4214
ADDRESS = "Bořivojova 54, Praha 3"


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()
    yield
    cache.clear()


def _register(client: APIClient, nickname: str) -> tuple[str, Account]:
    resp = client.post("/v1/account", data={"device_id": str(uuid.uuid4())}, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    account = Account.objects.get(public_id=resp.json()["id"])
    account.nickname = nickname
    account.save(update_fields=["nickname"])
    return resp.json()["token"], account


def _auth(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def _befriend(a: Account, b: Account) -> None:
    Friendship.objects.create(requester=a, recipient=b, status=Friendship.Status.ACCEPTED)


@pytest.fixture
def party(client):
    host_token, host = _register(client, "klara")
    guest_token, guest = _register(client, "jirka")
    other_token, other = _register(client, "petra")
    _befriend(host, guest)
    _befriend(host, other)
    _befriend(guest, other)
    return {
        "host": (host_token, host),
        "guest": (guest_token, guest),
        "other": (other_token, other),
    }


def _home_plan(client, token, *, days=3, recipients=None, client_id=None, scheduled=True):
    body = {
        "client_id": client_id or str(uuid.uuid4()),
        "place_kind": "home",
        "name": "U @klara doma",
        "address": ADDRESS,
        "message": "Vařím guláš.",
    }
    if scheduled:
        body["scheduled_for"] = (timezone.now() + timedelta(days=days)).isoformat()
    if recipients is not None:
        body["recipient_ids"] = [str(r.public_id) for r in recipients]
    return client.post("/v1/friends/pub-activity", data=body, format="json", **_auth(token))


@pytest.fixture
def today_reaches_two_hours_ahead(monkeypatch):
    from pubs.api import views

    prague_today_bounds = views._prague_today_bounds

    def bounds(now=None):
        start, end = prague_today_bounds(now)
        return start, end + timedelta(hours=3)

    monkeypatch.setattr(views, "_prague_today_bounds", bounds)


@pytest.mark.django_db
def test_released_plan_payload_still_creates_one_todays_plan(client, party, today_reaches_two_hours_ahead):
    token, host = party["host"]
    guest_token, _ = party["guest"]
    soon = (timezone.now() + timedelta(hours=2)).isoformat()
    legacy = {
        "client_id": str(uuid.uuid4()),
        "name": "U Zlatého tygra",
        "lat": LAT,
        "lng": LNG,
        "city": "Praha",
        "external_id": "",
        "message": "",
        "scheduled_for": soon,
    }
    resp = client.post("/v1/friends/pub-activity", data=legacy, format="json", **_auth(token))
    assert resp.status_code == status.HTTP_201_CREATED
    assert resp.json()["kind"] == "plan"
    # A second released plan replaces the first, exactly as before.
    resp2 = client.post(
        "/v1/friends/pub-activity",
        data={**legacy, "client_id": str(uuid.uuid4()), "name": "Lokál"},
        format="json",
        **_auth(token),
    )
    assert resp2.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED)
    assert FriendPubActivity.objects.filter(account=host, active=True, kind="plan").count() == 1
    dashboard = client.get("/v1/friends", **_auth(guest_token)).json()
    assert [plan["name"] for plan in dashboard["plans"]] == ["Lokál"]


@pytest.mark.django_db
def test_released_plan_does_not_replace_a_new_look_plan(client, party):
    token, host = party["host"]
    assert _home_plan(client, token).status_code == status.HTTP_201_CREATED
    legacy = {
        "client_id": str(uuid.uuid4()),
        "name": "U Zlatého tygra",
        "lat": LAT,
        "lng": LNG,
        "scheduled_for": (timezone.now() + timedelta(hours=2)).isoformat(),
    }
    assert client.post("/v1/friends/pub-activity", data=legacy, format="json", **_auth(token)).status_code == 201
    names = set(FriendPubActivity.objects.filter(account=host, active=True).values_list("name", flat=True))
    assert names == {"U @klara doma", "U Zlatého tygra"}


@pytest.mark.django_db
def test_home_plan_days_ahead_and_several_plans(client, party):
    token, host = party["host"]
    guest_token, _ = party["guest"]
    first = _home_plan(client, token, days=5)
    second = _home_plan(client, token, days=9)
    assert first.status_code == second.status_code == status.HTTP_201_CREATED
    assert first.json()["place_kind"] == "home"
    assert first.json()["address"] == ADDRESS
    assert first.json()["lat"] is None
    assert first.json()["cache_key"] == ""

    plans = client.get("/v1/friends/plans", **_auth(guest_token)).json()["plans"]
    assert [p["id"] for p in plans] == [first.json()["id"], second.json()["id"]]
    assert plans[0]["address"] == ADDRESS
    # Not today, so released clients do not see it yet.
    assert client.get("/v1/friends", **_auth(guest_token)).json()["plans"] == []
    # The invitees were told, without the address.
    note = FriendNotification.objects.filter(recipient=party["guest"][1]).first()
    assert note is not None and ADDRESS not in note.body and "U @klara doma" in note.body


@pytest.mark.django_db
def test_parta_live_view_carries_invitations_and_304s_until_someone_answers(client, party):
    token, _ = party["host"]
    guest_token, _ = party["guest"]
    other_token, _ = party["other"]
    plan = _home_plan(client, token, days=2).json()

    live = client.get("/v1/friends/live?view=parta", **_auth(guest_token))
    assert live.status_code == status.HTTP_200_OK
    body = live.json()
    assert body["parta_plans"] == client.get("/v1/friends/plans", **_auth(guest_token)).json()["plans"]
    assert [p["id"] for p in body["parta_plans"]] == [plan["id"]]
    assert "plans" not in body and "my_plan" not in body
    assert {"active_friends", "presence", "home_presence", "incoming_count", "unread_count"} <= set(body)

    unchanged = client.get("/v1/friends/live?view=parta", HTTP_IF_NONE_MATCH=live["ETag"], **_auth(guest_token))
    assert unchanged.status_code == status.HTTP_304_NOT_MODIFIED
    plans = client.get("/v1/friends/plans", **_auth(guest_token))
    assert client.get("/v1/friends/plans", HTTP_IF_NONE_MATCH=plans["ETag"], **_auth(guest_token)).status_code == 304

    answered = client.post(
        f"/v1/friends/pub-activity/{plan['id']}/respond", data={"response": "going"}, format="json", **_auth(other_token)
    )
    assert answered.status_code == status.HTTP_200_OK
    changed = client.get("/v1/friends/live?view=parta", HTTP_IF_NONE_MATCH=live["ETag"], **_auth(guest_token))
    assert changed.status_code == status.HTTP_200_OK
    assert changed.json()["parta_plans"][0]["responses"]["going"] == 1


@pytest.mark.django_db
def test_plan_beyond_two_weeks_is_rejected(client, party):
    token, _ = party["host"]
    resp = _home_plan(client, token, days=15)
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.json()["code"] == "invalid_schedule"


@pytest.mark.django_db
def test_pub_plan_needs_coordinates(client, party):
    token, _ = party["host"]
    resp = client.post(
        "/v1/friends/pub-activity",
        data={"client_id": str(uuid.uuid4()), "place_kind": "pub", "name": "Lokál"},
        format="json",
        **_auth(token),
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_create_retry_with_same_client_id_is_idempotent(client, party):
    token, host = party["host"]
    client_id = str(uuid.uuid4())
    assert _home_plan(client, token, client_id=client_id).status_code == 201
    assert _home_plan(client, token, client_id=client_id).status_code == 200
    assert FriendPubActivity.objects.filter(account=host).count() == 1
    assert FriendNotification.objects.filter(kind="friend_plan").count() == 2  # two invitees, once


@pytest.mark.django_db
def test_targeted_plan_and_its_address_stay_with_invitees(client, party):
    token, _ = party["host"]
    _, guest = party["guest"]
    other_token, _ = party["other"]
    plan = _home_plan(client, token, recipients=[guest]).json()
    assert client.get("/v1/friends/plans", **_auth(other_token)).json()["plans"] == []
    detail = client.get(f"/v1/friends/pub-activity/{plan['id']}", **_auth(other_token))
    assert detail.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_detail_people_owner_sees_silent_invitee_sees_who_goes(client, party):
    token, _ = party["host"]
    guest_token, guest = party["guest"]
    other_token, other = party["other"]
    plan = _home_plan(client, token).json()
    client.post(
        f"/v1/friends/pub-activity/{plan['id']}/respond",
        data={"response": "maybe"},
        format="json",
        **_auth(guest_token),
    )
    owner_view = client.get(f"/v1/friends/pub-activity/{plan['id']}", **_auth(token)).json()
    assert [p["nickname"] for p in owner_view["people"]["maybe"]] == ["jirka"]
    assert [p["nickname"] for p in owner_view["people"]["silent"]] == ["petra"]
    assert owner_view["invitee_count"] == 2
    invitee_view = client.get(f"/v1/friends/pub-activity/{plan['id']}", **_auth(other_token)).json()
    assert invitee_view["people"]["maybe"] == []
    assert invitee_view["people"]["maybe_count"] == 1
    assert invitee_view["people"]["silent"] == []


@pytest.mark.django_db
def test_remind_pushes_silent_once_per_hour(client, party):
    token, _ = party["host"]
    guest_token, _ = party["guest"]
    _, other = party["other"]
    plan = _home_plan(client, token).json()
    client.post(
        f"/v1/friends/pub-activity/{plan['id']}/respond",
        data={"response": "going"},
        format="json",
        **_auth(guest_token),
    )
    resp = client.post(f"/v1/friends/pub-activity/{plan['id']}/remind", **_auth(token))
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json() == {"reminded": 1}
    assert FriendNotification.objects.filter(recipient=other, kind="friend_plan").count() == 2
    again = client.post(f"/v1/friends/pub-activity/{plan['id']}/remind", **_auth(token))
    assert again.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert again.json()["code"] == "remind_too_soon"
    # Only the host can remind.
    other_resp = client.post(f"/v1/friends/pub-activity/{plan['id']}/remind", **_auth(guest_token))
    assert other_resp.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_patch_edits_owner_plan_and_tells_invitees(client, party):
    token, _ = party["host"]
    guest_token, guest = party["guest"]
    plan = _home_plan(client, token).json()
    new_time = (timezone.now() + timedelta(days=4)).replace(microsecond=0)
    resp = client.patch(
        f"/v1/friends/pub-activity/{plan['id']}",
        data={"scheduled_for": new_time.isoformat(), "message": "Přines chipsy."},
        format="json",
        **_auth(token),
    )
    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert body["message"] == "Přines chipsy."
    assert body["address"] == ADDRESS  # untouched by a partial edit
    assert body["place_kind"] == "home"
    assert FriendNotification.objects.filter(recipient=guest, title="Změna plánu").exists()
    forbidden = client.patch(
        f"/v1/friends/pub-activity/{plan['id']}",
        data={"message": "x"},
        format="json",
        **_auth(guest_token),
    )
    assert forbidden.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_undated_plan_can_be_edited_dated_and_undated_again_keeping_answers(client, party):
    token, host = party["host"]
    guest_token, guest = party["guest"]
    plan = _home_plan(client, token, scheduled=False).json()
    assert plan["kind"] == "live" and plan["scheduled_for"] is None
    client.post(
        f"/v1/friends/pub-activity/{plan['id']}/respond",
        data={"response": "going"},
        format="json",
        **_auth(guest_token),
    )
    url = f"/v1/friends/pub-activity/{plan['id']}"

    edited = client.patch(url, data={"message": "Přines chipsy.", "address": "Vinohradská 1"}, format="json", **_auth(token))
    assert edited.status_code == status.HTTP_200_OK
    assert edited.json()["kind"] == "live" and edited.json()["scheduled_for"] is None
    assert edited.json()["started_at"] == plan["started_at"]
    assert edited.json()["address"] == "Vinohradská 1"

    saturday = (timezone.now() + timedelta(days=4)).replace(microsecond=0)
    dated = client.patch(url, data={"scheduled_for": saturday.isoformat()}, format="json", **_auth(token))
    assert dated.status_code == status.HTTP_200_OK
    assert dated.json()["kind"] == "plan"
    assert dated.json()["scheduled_for"] is not None
    assert [p["nickname"] for p in dated.json()["people"]["going"]] == ["jirka"]
    guest_plans = client.get("/v1/friends/plans", **_auth(guest_token)).json()["plans"]
    assert [(p["id"], p["kind"], p["my_response"]) for p in guest_plans] == [(plan["id"], "plan", "going")]

    undated = client.patch(url, data={"scheduled_for": None}, format="json", **_auth(token))
    assert undated.status_code == status.HTTP_200_OK
    assert undated.json()["kind"] == "live" and undated.json()["scheduled_for"] is None
    assert [p["nickname"] for p in undated.json()["people"]["going"]] == ["jirka"]
    row = FriendPubActivity.objects.get(public_id=plan["id"])
    assert row.active and row.expires_at > timezone.now() + timedelta(hours=7)
    assert FriendNotification.objects.filter(recipient=guest, title="Změna plánu").count() == 3
    assert FriendPubActivity.objects.filter(account=host, active=True).count() == 1


@pytest.mark.django_db
def test_released_payloads_unchanged_by_editing_undated_plans(client, party, today_reaches_two_hours_ahead):
    token, host = party["host"]
    guest_token, _ = party["guest"]
    # A released client's live broadcast: no place_kind, no scheduled_for.
    released_live = {
        "client_id": str(uuid.uuid4()),
        "name": "U Zlatého tygra",
        "lat": LAT,
        "lng": LNG,
        "city": "Praha",
        "external_id": "",
        "message": "",
    }
    created = client.post("/v1/friends/pub-activity", data=released_live, format="json", **_auth(token))
    assert created.status_code == status.HTTP_201_CREATED
    assert created.json()["kind"] == "live"
    assert "place_kind" not in created.json()
    # It is presence, not a plan: the edit path does not touch it.
    patched = client.patch(
        f"/v1/friends/pub-activity/{created.json()['id']}", data={"message": "x"}, format="json", **_auth(token)
    )
    assert patched.status_code == status.HTTP_404_NOT_FOUND
    assert FriendPubActivity.objects.get(public_id=created.json()["id"]).message == ""
    dashboard = client.get("/v1/friends", **_auth(guest_token)).json()
    assert [row["id"] for row in dashboard["active_friends"]] == [created.json()["id"]]
    # A released plan still lands in the released plans slice.
    released_plan = {**released_live, "client_id": str(uuid.uuid4()), "scheduled_for": (timezone.now() + timedelta(hours=2)).isoformat()}
    plan = client.post("/v1/friends/pub-activity", data=released_plan, format="json", **_auth(token)).json()
    assert plan["kind"] == "plan"
    assert [p["name"] for p in client.get("/v1/friends", **_auth(guest_token)).json()["plans"]] == ["U Zlatého tygra"]


@pytest.mark.django_db
def test_cancel_new_look_plan_tells_invitees(client, party):
    token, _ = party["host"]
    _, guest = party["guest"]
    plan = _home_plan(client, token).json()
    resp = client.delete(f"/v1/friends/pub-activity/{plan['id']}", **_auth(token))
    assert resp.json() == {"ended": True}
    assert FriendNotification.objects.filter(recipient=guest, title="Plán se ruší").exists()


@pytest.mark.django_db
def test_ping_friend_once_per_half_hour(client, party):
    token, _ = party["host"]
    _, guest = party["guest"]
    resp = client.post(f"/v1/friends/{guest.public_id}/ping", data={}, format="json", **_auth(token))
    assert resp.status_code == status.HTTP_201_CREATED
    assert FriendNotification.objects.filter(recipient=guest, kind="friend_ping").count() == 1
    again = client.post(f"/v1/friends/{guest.public_id}/ping", data={}, format="json", **_auth(token))
    assert again.status_code == status.HTTP_429_TOO_MANY_REQUESTS


@pytest.mark.django_db
def test_ping_respects_friendship_blocks_and_ghost(client, party):
    token, host = party["host"]
    stranger_token, stranger = _register(client, "cizinec")
    assert (
        client.post(f"/v1/friends/{stranger.public_id}/ping", data={}, format="json", **_auth(token)).status_code
        == status.HTTP_404_NOT_FOUND
    )
    _, guest = party["guest"]
    FriendBlock.objects.create(blocker=guest, blocked=host)
    assert (
        client.post(f"/v1/friends/{guest.public_id}/ping", data={}, format="json", **_auth(token)).status_code
        == status.HTTP_404_NOT_FOUND
    )
    _, other = party["other"]
    host.ghost_mode = True
    host.save(update_fields=["ghost_mode"])
    resp = client.post(f"/v1/friends/{other.public_id}/ping", data={}, format="json", **_auth(token))
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert not FriendNotification.objects.filter(kind="friend_ping").exists()


@pytest.mark.django_db
def test_home_evening_checkin_and_what_outsiders_see(client, party):
    token, host = party["host"]
    guest_token, guest = party["guest"]
    other_token, _ = party["other"]
    # Only Jirka is invited; Petra is a friend of both but outside the evening.
    evening = _home_plan(client, token, recipients=[guest], scheduled=False).json()
    assert evening["kind"] == "live"
    client_id = str(uuid.uuid4())
    first = client.post(
        f"/v1/friends/pub-activity/{evening['id']}/checkin",
        data={"client_id": client_id},
        format="json",
        **_auth(guest_token),
    )
    assert first.status_code == status.HTTP_201_CREATED
    assert [p["nickname"] for p in first.json()["present"]] == ["klara", "jirka"]
    retry = client.post(
        f"/v1/friends/pub-activity/{evening['id']}/checkin",
        data={"client_id": client_id},
        format="json",
        **_auth(guest_token),
    )
    assert retry.status_code == status.HTTP_200_OK
    assert FriendHomeCheckin.objects.filter(account=guest).count() == 1

    live = client.get("/v1/friends/live", **_auth(other_token)).json()
    rows = {row["account"]["nickname"]: row for row in live["home_presence"]}
    assert set(rows) == {"klara", "jirka"}
    assert all(row["place"] == "home" and row["activity_id"] is None for row in rows.values())
    raw = str(live)
    assert ADDRESS not in raw and "U @klara doma" not in raw
    dashboard = client.get("/v1/friends", **_auth(other_token)).json()
    assert ADDRESS not in str(dashboard)

    # An invited viewer can open the evening from the row.
    host_live = client.get("/v1/friends/live", **_auth(token)).json()
    assert host_live["home_presence"][0]["activity_id"] == evening["id"]

    left = client.delete(f"/v1/friends/pub-activity/{evening['id']}/checkin", **_auth(guest_token))
    assert left.json() == {"left": True}
    assert client.delete(f"/v1/friends/pub-activity/{evening['id']}/checkin", **_auth(guest_token)).json() == {
        "left": False
    }
    other_checkin = client.post(
        f"/v1/friends/pub-activity/{evening['id']}/checkin",
        data={"client_id": str(uuid.uuid4())},
        format="json",
        **_auth(other_token),
    )
    assert other_checkin.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_home_presence_respects_ghost_and_sharing(client, party):
    token, host = party["host"]
    guest_token, _ = party["guest"]
    _home_plan(client, token, scheduled=False)
    host.share_drinks_with_parta = False
    host.save(update_fields=["share_drinks_with_parta"])
    assert client.get("/v1/friends/live", **_auth(guest_token)).json()["home_presence"] == []


@pytest.mark.django_db
def test_home_presence_asks_who_sees_an_evening_only_when_there_is_one(party, django_assert_num_queries):
    _, host = party["host"]
    _, guest = party["guest"]
    with django_assert_num_queries(2):
        assert home_presence_slice(host, [guest.id], timezone.now()) == []


@pytest.mark.django_db
def test_the_light_live_views_repeat_the_full_answer_with_fewer_queries(client, party):
    host_token, host = party["host"]
    guest_token, _ = party["guest"]
    other_token, other = party["other"]
    for token in (host_token, guest_token, other_token):
        body = {"client_id": str(uuid.uuid4()), "name": "U Tygra", "lat": LAT, "lng": LNG}
        assert client.post("/v1/friends/pub-activity", body, format="json", **_auth(token)).status_code in (200, 201)
    other.ghost_mode = True
    other.save(update_fields=["ghost_mode"])

    def get(view):
        with CaptureQueriesContext(connection) as queries:
            response = client.get("/v1/friends/live" + view, **_auth(guest_token))
        return response.json(), len(queries)

    full, full_queries = get("")
    on_map, map_queries = get("?view=map")
    badge, badge_queries = get("?view=badge")

    assert [row["account"]["nickname"] for row in full["active_friends"]] == ["klara"]
    assert full["my_active_activity"] is not None
    assert on_map == {"active_friends": full["active_friends"]}
    assert badge == {
        key: full[key]
        for key in ("active_friends", "my_active_activity", "incoming_count", "unread_count", "unread_messages")
    }
    assert map_queries < badge_queries < full_queries
    assert get("?view=unknown")[0] == full


@pytest.mark.django_db
def test_checkin_too_early(client, party):
    token, _ = party["host"]
    guest_token, _ = party["guest"]
    plan = _home_plan(client, token, days=2).json()
    resp = client.post(
        f"/v1/friends/pub-activity/{plan['id']}/checkin",
        data={"client_id": str(uuid.uuid4())},
        format="json",
        **_auth(guest_token),
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.json()["code"] == "too_early"


def _beer(account, drank_at, cache_key="u2fkbn1z"):
    DrinkLog.objects.create(
        account=account,
        client_id=uuid.uuid4(),
        cache_key=cache_key,
        name="U Zlatého tygra",
        lat=LAT,
        lng=LNG,
        beer_name="Plzeň",
        drink_type=DrinkLog.DrinkType.BEER,
        drank_at=drank_at,
    )


@pytest.mark.django_db
def test_duel_month_window_and_recent_together_beers(client, party):
    token, host = party["host"]
    _, guest = party["guest"]
    evening = timezone.now() - timedelta(hours=1)
    for account in (host, guest):
        PubVisit.objects.create(
            account=account,
            client_id=uuid.uuid4(),
            cache_key="u2fkbn1z",
            name="U Zlatého tygra",
            lat=LAT,
            lng=LNG,
            started_at=evening,
            client_updated_at=evening,
        )
    _beer(host, evening)
    _beer(host, evening)
    _beer(guest, evening)

    duel = client.get(f"/v1/friends/{guest.public_id}/duel?window=month", **_auth(token)).json()
    assert duel["window"] == "month"
    assert duel["me"]["beers"] == 2 and duel["them"]["beers"] == 1

    profile = client.get(f"/v1/friends/{guest.public_id}", **_auth(token)).json()
    assert profile["recent_together"][0]["beers"] == 2


@pytest.mark.django_db
def test_month_period_on_boards(client, party):
    token, _ = party["host"]
    board = client.get("/v1/leaderboards?category=beers&period=month", **_auth(token))
    assert board.status_code == status.HTTP_200_OK
    assert board.json()["period"] == "month"
    pubs = client.get("/v1/pubs/beer-board?period=month", **_auth(token))
    assert pubs.status_code == status.HTTP_200_OK
    assert pubs.json()["period"] == "month"
    assert pubs.json()["period_start"].endswith("-01")


@pytest.mark.django_db
def test_public_profile_page_only_for_public_accounts(client, party):
    _, host = party["host"]
    page = client.get("/u/klara")
    assert page.status_code == status.HTTP_200_OK
    assert b"@klara" in page.content
    assert page.headers["X-Robots-Tag"] == "noindex, nofollow"
    host.is_public = False
    host.save(update_fields=["is_public"])
    assert client.get("/u/klara").status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_claim_moves_home_checkins_and_style_votes(client, party):
    token, _host = party["host"]
    guest_token, guest = party["guest"]
    _target_token, target = _register(client, "cilovy")
    evening = _home_plan(client, token, recipients=[guest], scheduled=False).json()
    client.post(
        f"/v1/friends/pub-activity/{evening['id']}/checkin",
        data={"client_id": str(uuid.uuid4())},
        format="json",
        **_auth(guest_token),
    )
    brand = BeerBrand.objects.create(key="claim-brand", name="Claim")
    product = {"brand": brand, "brand_key": brand.key, "brand_name": brand.name}
    kozel = BeerProduct.objects.create(key="claim-kozel", name="Kozel 11", **product)
    bernard = BeerProduct.objects.create(key="claim-bernard", name="Bernard 12", **product)
    BeerStyleVote.objects.create(account=guest, product=kozel, style="pale")
    BeerStyleVote.objects.create(account=guest, product=bernard, style="amber")
    BeerStyleVote.objects.create(account=target, product=bernard, style="dark")

    with transaction.atomic():
        accounts._merge_anonymous_account(guest, target)

    assert FriendHomeCheckin.objects.filter(account=target).count() == 1
    votes = dict(BeerStyleVote.objects.filter(account=target).values_list("product__key", "style"))
    assert votes == {"claim-kozel": "pale", "claim-bernard": "dark"}


@pytest.mark.django_db
def test_late_offline_invite_keeps_its_time_and_never_restarts(client, party):
    token, host = party["host"]
    body = {"place_kind": "home", "name": "U @klara doma", "address": ADDRESS}

    stale = client.post(
        "/v1/friends/pub-activity",
        data={**body, "client_id": str(uuid.uuid4()), "scheduled_for": (timezone.now() - timedelta(days=2)).isoformat()},
        format="json",
        **_auth(token),
    )
    assert stale.status_code == status.HTTP_400_BAD_REQUEST
    assert stale.json()["code"] == "expired_activity"

    sent_at = timezone.now() - timedelta(minutes=40)
    late = client.post(
        "/v1/friends/pub-activity",
        data={**body, "client_id": str(uuid.uuid4()), "started_at": sent_at.isoformat()},
        format="json",
        **_auth(token),
    )
    assert late.status_code == status.HTTP_201_CREATED
    activity = FriendPubActivity.objects.filter(account=host).latest("pk")
    assert abs((activity.started_at - sent_at).total_seconds()) < 1


@pytest.mark.django_db
def test_edit_switches_an_invite_back_to_the_whole_party(client, party):
    token, _host = party["host"]
    _guest_token, guest = party["guest"]
    other_token, _other = party["other"]
    plan_id = _home_plan(client, token, recipients=[guest]).json()["id"]

    def other_sees() -> bool:
        plans = client.get("/v1/friends/plans", **_auth(other_token)).json()["plans"]
        return any(row["id"] == plan_id for row in plans)

    assert not other_sees()
    resp = client.patch(
        f"/v1/friends/pub-activity/{plan_id}", data={"recipient_ids": None}, format="json", **_auth(token)
    )
    assert resp.status_code == status.HTTP_200_OK
    assert other_sees()


@pytest.mark.django_db
def test_started_plan_can_still_be_edited(client, party, monkeypatch):
    token, _host = party["host"]
    _guest_token, guest = party["guest"]
    plan_id = _home_plan(client, token, days=1, recipients=[guest]).json()["id"]
    later = timezone.now() + timedelta(days=1, hours=1)
    monkeypatch.setattr("pubs.api.parta_views.dj_timezone.now", lambda: later)

    resp = client.patch(
        f"/v1/friends/pub-activity/{plan_id}",
        data={"message": "Guláš je hotový.", "recipient_ids": None},
        format="json",
        **_auth(token),
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.json()["message"] == "Guláš je hotový."
