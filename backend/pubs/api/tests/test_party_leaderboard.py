from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from pubs.api.party_leaderboard_views import party_period_bounds
from pubs.api.tests.test_leaderboards import _auth, _drink, _register, _visit
from pubs.models import AccountUsageStats, FriendBlock, Friendship

PRAGUE = ZoneInfo("Europe/Prague")
URL = "/v1/friends/leaderboard"


@pytest.fixture
def client():
    return APIClient()


def _befriend(me, other, status_=Friendship.Status.ACCEPTED):
    Friendship.objects.create(requester=me, recipient=other, status=status_, responded_at=timezone.now())


def _drinks(account, n, **kwargs):
    for _ in range(n):
        _drink(account, **kwargs)


def _by_nick(body):
    return {entry["account"]["nickname"]: entry for entry in body["entries"]}


@pytest.mark.django_db
def test_beers_week_ranks_me_and_accepted_friends_only(client):
    token, me = _register(client, "janek")
    _, kuba = _register(client, "kuba")
    _, verca = _register(client, "verca")
    _, stranger = _register(client, "cizi")
    _, pending = _register(client, "ceka")
    _, blocked = _register(client, "blok")
    _befriend(me, kuba)
    _befriend(verca, me)
    _befriend(me, pending, Friendship.Status.PENDING)
    _befriend(me, blocked)
    FriendBlock.objects.create(blocker=me, blocked=blocked)
    _drinks(kuba, 3, cache_key="u2fkbn1z")
    _drink(kuba, cache_key="u2fkbn2a")
    _drinks(me, 2)
    _drinks(stranger, 9)
    _drinks(pending, 9)
    _drinks(blocked, 9)
    _visit(me, cache_key="u2fkbn9x")

    resp = client.get(f"{URL}?category=beers&period=week", **_auth(token))

    assert resp.status_code == status.HTTP_200_OK
    body = resp.json()
    assert body["category"] == "beers"
    assert body["period"] == "week"
    assert body["compares_previous"] is True
    start = datetime.fromisoformat(body["period_start"])
    end = datetime.fromisoformat(body["period_end"])
    assert start.weekday() == 0 and (start.hour, start.minute) == (0, 0)
    assert end.date() - start.date() == timedelta(days=7)
    assert [entry["account"]["nickname"] for entry in body["entries"]] == ["kuba", "janek", "verca"]
    rows = _by_nick(body)
    assert rows["kuba"] | {"account": None} == {
        "account": None,
        "is_me": False,
        "counted": True,
        "rank": 1,
        "previous_rank": None,
        "score": 4,
        "beers": 4,
        "evenings": 2,
        "pubs": 2,
        "mapper_level": None,
        "mapper_title": None,
    }
    assert rows["janek"]["is_me"] is True
    assert (rows["janek"]["rank"], rows["janek"]["score"], rows["janek"]["pubs"]) == (2, 2, 2)
    assert (rows["verca"]["rank"], rows["verca"]["score"], rows["verca"]["counted"]) == (None, 0, True)


@pytest.mark.django_db
def test_friend_who_hides_drinking_shows_no_numbers(client):
    token, me = _register(client, "janek")
    _, quiet = _register(client, "tichy")
    _, ghost = _register(client, "duch")
    _, banned = _register(client, "podvodnik")
    for friend in (quiet, ghost, banned):
        _befriend(me, friend)
        _drinks(friend, 5)
    quiet.share_drinks_with_parta = False
    quiet.save(update_fields=["share_drinks_with_parta"])
    ghost.ghost_mode = True
    ghost.save(update_fields=["ghost_mode"])
    banned.excluded_from_leaderboards = True
    banned.save(update_fields=["excluded_from_leaderboards"])
    _drink(me)

    for category in ("beers", "pubs", "mapper"):
        body = client.get(f"{URL}?category={category}&period=week", **_auth(token)).json()
        assert body["entries"][0]["is_me"] is True
        for entry in body["entries"][1:]:
            assert {key: entry[key] for key in entry if key != "account"} == {
                "is_me": False,
                "counted": False,
                "rank": None,
                "previous_rank": None,
                "score": None,
                "beers": None,
                "evenings": None,
                "pubs": None,
                "mapper_level": None,
                "mapper_title": None,
            }


@pytest.mark.django_db
def test_my_numbers_stay_mine_when_i_hide_them(client):
    token, me = _register(client, "janek")
    me.share_drinks_with_parta = False
    me.ghost_mode = True
    me.save(update_fields=["share_drinks_with_parta", "ghost_mode"])
    _drinks(me, 2)

    body = client.get(URL, **_auth(token)).json()

    assert [(e["is_me"], e["rank"], e["score"]) for e in body["entries"]] == [(True, 1, 2)]


@pytest.mark.django_db
def test_beers_skip_suspect_rows_and_red_days_like_the_global_board(client, settings):
    settings.LEADERBOARD_BEER_RED_DAY = 5
    token, me = _register(client, "janek")
    _, kuba = _register(client, "kuba")
    _befriend(me, kuba)
    base = timezone.now()
    _drinks(kuba, 5, drank_at=base)
    _drink(me, drank_at=base)
    _drink(me, drank_at=base, is_suspect=True, suspect_reason="burst")
    _drink(me, drink_type="wine", drank_at=base)

    party = _by_nick(client.get(f"{URL}?category=beers&period=all", **_auth(token)).json())
    world = client.get("/v1/leaderboards?category=beers&period=all", **_auth(token)).json()

    assert (party["kuba"]["counted"], party["kuba"]["score"]) == (True, 0)
    assert party["janek"]["score"] == world["me"]["score"] == 1


@pytest.mark.django_db
def test_movement_against_last_week_and_shared_places(client):
    token, me = _register(client, "janek")
    _, kuba = _register(client, "kuba")
    _, petr = _register(client, "petr")
    _befriend(me, kuba)
    _befriend(me, petr)
    start, _end, previous_start = party_period_bounds("week", timezone.now())
    last_week = previous_start + timedelta(days=2, hours=18)
    _drinks(kuba, 4, drank_at=last_week)
    _drinks(me, 1, drank_at=last_week)
    _drinks(me, 3)
    _drinks(kuba, 2)
    _drinks(petr, 2)

    rows = _by_nick(client.get(f"{URL}?period=week", **_auth(token)).json())

    assert (rows["janek"]["rank"], rows["janek"]["previous_rank"]) == (1, 2)
    assert (rows["kuba"]["rank"], rows["kuba"]["previous_rank"]) == (2, 1)
    assert (rows["petr"]["rank"], rows["petr"]["previous_rank"]) == (2, None)
    assert start > last_week


@pytest.mark.django_db
def test_pubs_board_counts_distinct_places_and_all_time_has_no_end(client):
    token, me = _register(client, "janek")
    _, kuba = _register(client, "kuba")
    _befriend(me, kuba)
    _visit(kuba, cache_key="aaaaaaaa")
    _drink(kuba, cache_key="aaaaaaaa")
    _drink(kuba, cache_key="bbbbbbbb", drink_type="wine")
    _drink(me, cache_key="cccccccc")

    body = client.get(f"{URL}?category=pubs&period=all", **_auth(token)).json()

    assert (body["period_start"], body["period_end"], body["compares_previous"]) == (None, None, False)
    rows = _by_nick(body)
    assert (rows["kuba"]["rank"], rows["kuba"]["score"], rows["kuba"]["beers"], rows["kuba"]["evenings"]) == (1, 2, 1, 1)
    assert (rows["janek"]["rank"], rows["janek"]["score"]) == (2, 1)


@pytest.mark.django_db
def test_mapper_board_is_all_time_with_level(client):
    token, me = _register(client, "janek")
    _, kuba = _register(client, "kuba")
    _befriend(me, kuba)
    AccountUsageStats.objects.create(account=kuba, mapper_xp=120)

    body = client.get(f"{URL}?category=mapper&period=week", **_auth(token)).json()

    assert body["period"] == "all"
    rows = _by_nick(body)
    assert rows["kuba"]["score"] == 120
    assert rows["kuba"]["mapper_level"] >= 1
    assert rows["kuba"]["mapper_title"]
    assert rows["kuba"]["beers"] is None
    assert (rows["janek"]["rank"], rows["janek"]["score"]) == (None, 0)


@pytest.mark.django_db
def test_rejects_unknown_params_and_anonymous_calls(client):
    token, _me = _register(client, "janek")

    bad = client.get(f"{URL}?period=month", **_auth(token))
    anonymous = client.get(URL)

    assert bad.status_code == status.HTTP_400_BAD_REQUEST
    assert bad.json()["code"] == "invalid_params"
    assert anonymous.status_code == status.HTTP_401_UNAUTHORIZED


def test_period_bounds_follow_prague_calendar_across_dst():
    sunday_night = datetime(2026, 3, 29, 23, 30, tzinfo=PRAGUE)
    start, end, previous = party_period_bounds("week", sunday_night)
    assert (start, end, previous) == (
        datetime(2026, 3, 23, tzinfo=PRAGUE),
        datetime(2026, 3, 30, tzinfo=PRAGUE),
        datetime(2026, 3, 16, tzinfo=PRAGUE),
    )
    start, end, previous = party_period_bounds("year", datetime(2026, 12, 31, 23, 59, tzinfo=PRAGUE))
    assert (start.year, end.year, previous.year) == (2026, 2027, 2025)
