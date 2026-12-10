from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.db.models import Q
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

import pubs.accounts as accounts
from pubs.api import party_views
from pubs.api.party_views import _serialize_evening
from pubs.models import (
    Account,
    DrinkLog,
    FriendBlock,
    Friendship,
    PartyEvening,
    PartyEveningCode,
    PartyEveningDrink,
    PartyEveningMember,
)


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
            "friends": "10000/min",
            "friends_dashboard": "10000/min",
        },
    }


def _register(client: APIClient, nickname: str) -> tuple[str, Account]:
    response = client.post("/v1/account", data={"device_id": str(uuid.uuid4())}, format="json")
    assert response.status_code == status.HTTP_201_CREATED
    account = Account.objects.get(public_id=response.json()["id"])
    account.nickname = nickname
    account.save(update_fields=["nickname"])
    return response.json()["token"], account


def _auth(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def _friend(left: Account, right: Account) -> None:
    Friendship.objects.create(
        requester=left,
        recipient=right,
        status=Friendship.Status.ACCEPTED,
    )


def _create(client: APIClient, token: str, code: str = "PRAH24"):
    return client.post(
        "/v1/party-evenings",
        data={
            "client_id": str(uuid.uuid4()),
            "join_code": code,
            "pub_name": "U Zlatého tygra",
            "pub_city": "Praha",
        },
        format="json",
        **_auth(token),
    )


@pytest.mark.django_db
def test_ended_history_is_recent_bounded_and_requires_explicit_membership(client, monkeypatch):
    host_token, _host = _register(client, "host")
    member_token, _member = _register(client, "member")
    stranger_token, _stranger = _register(client, "stranger")

    assert _create(client, host_token, code="PRVA24").status_code == 201
    assert client.post("/v1/party-evenings/PRVA24/join", **_auth(member_token)).status_code == 200
    assert client.delete("/v1/party-evenings/PRVA24/join", **_auth(member_token)).status_code == 200
    assert client.post("/v1/party-evenings/PRVA24/end", **_auth(host_token)).status_code == 200

    assert _create(client, host_token, code="DRUHY2").status_code == 201
    assert client.post("/v1/party-evenings/DRUHY2/join", **_auth(member_token)).status_code == 200
    assert client.post("/v1/party-evenings/DRUHY2/end", **_auth(host_token)).status_code == 200

    # A currently running table is never part of recap history.
    assert _create(client, host_token, code="AKTYV2").status_code == 201
    assert client.post("/v1/party-evenings/AKTYV2/join", **_auth(member_token)).status_code == 200

    monkeypatch.setattr(party_views, "PARTY_HISTORY_MAX_EVENINGS", 1)
    response = client.get("/v1/party-evenings/history", **_auth(member_token))

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "evenings": [
            {
                "id": str(PartyEvening.objects.get(join_code="DRUHY2").public_id),
                "join_code": "DRUHY2",
                "pub_name": "U Zlatého tygra",
                "pub_city": "Praha",
                "started_at": PartyEvening.objects.get(join_code="DRUHY2").started_at.isoformat(),
                "ended_at": PartyEvening.objects.get(join_code="DRUHY2").ended_at.isoformat(),
                "is_host": False,
            }
        ],
        "truncated": True,
    }
    assert client.get("/v1/party-evenings/history", **_auth(stranger_token)).json() == {
        "evenings": [],
        "truncated": False,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("guard", ["member_ghost", "host_ghost", "blocked"])
def test_ended_history_honours_current_privacy_guards(client, guard):
    host_token, host = _register(client, "host")
    member_token, member = _register(client, "member")
    assert _create(client, host_token).status_code == 201
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    assert client.post("/v1/party-evenings/PRAH24/end", **_auth(host_token)).status_code == 200

    if guard == "member_ghost":
        member.ghost_mode = True
        member.save(update_fields=["ghost_mode"])
    elif guard == "host_ghost":
        host.ghost_mode = True
        host.save(update_fields=["ghost_mode"])
    elif guard == "blocked":
        FriendBlock.objects.create(blocker=member, blocked=host)

    response = client.get("/v1/party-evenings/history", **_auth(member_token))

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {"evenings": [], "truncated": False}


@pytest.mark.django_db
def test_ended_recap_survives_host_deletion_without_exposing_identity(client):
    host_token, host = _register(client, "host")
    member_token, member = _register(client, "member")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    assert client.post("/v1/party-evenings/PRAH24/end", **_auth(host_token)).status_code == 200

    host.status = Account.Status.PENDING_DELETION
    host.save(update_fields=["status"])

    history = client.get("/v1/party-evenings/history", **_auth(member_token))
    record = client.get("/v1/party-evenings/PRAH24/record", **_auth(member_token))
    detail = client.get("/v1/party-evenings/PRAH24", **_auth(member_token))

    assert [row["join_code"] for row in history.json()["evenings"]] == ["PRAH24"]
    assert record.status_code == status.HTTP_200_OK
    assert detail.status_code == status.HTTP_404_NOT_FOUND
    serialized = _serialize_evening(
        PartyEvening.objects.select_related("host").get(join_code="PRAH24"),
        member,
    )
    assert serialized["host"] == {
        "id": "deleted",
        "nickname": None,
        "display_name": "Smazaný hráč",
        "avatar_url": None,
    }
    assert serialized["members"] == [
        {
            "id": str(member.public_id),
            "nickname": "member",
            "display_name": "",
            "avatar_url": None,
        }
    ]

    host.delete()

    history_after_purge = client.get("/v1/party-evenings/history", **_auth(member_token))
    record_after_purge = client.get(
        "/v1/party-evenings/PRAH24/record",
        **_auth(member_token),
    )
    assert [row["join_code"] for row in history_after_purge.json()["evenings"]] == [
        "PRAH24"
    ]
    assert record_after_purge.status_code == status.HTTP_200_OK


@pytest.mark.django_db
def test_pending_deletion_host_does_not_bypass_an_existing_recap_block(client):
    host_token, host = _register(client, "host")
    member_token, member = _register(client, "member")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    assert client.post("/v1/party-evenings/PRAH24/end", **_auth(host_token)).status_code == 200
    FriendBlock.objects.create(blocker=host, blocked=member)
    host.status = Account.Status.PENDING_DELETION
    host.save(update_fields=["status"])

    history = client.get("/v1/party-evenings/history", **_auth(member_token))
    record = client.get("/v1/party-evenings/PRAH24/record", **_auth(member_token))

    assert history.json() == {"evenings": [], "truncated": False}
    assert record.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_friends_join_explicit_evening_share_drink_and_see_chronological_feed(client):
    host_token, host = _register(client, "host")
    friend_token, friend = _register(client, "kamos")
    _friend(host, friend)

    created = _create(client, host_token)
    assert created.status_code == status.HTTP_201_CREATED
    assert created.json()["is_host"] is True
    assert created.json()["host"]["nickname"] == "host"
    assert created.json()["join_url"].endswith("/PRAH24")
    assert "lat" not in created.json()

    joined = client.post("/v1/party-evenings/PRAH24/join", **_auth(friend_token))
    assert joined.status_code == status.HTTP_200_OK
    assert [member["nickname"] for member in joined.json()["members"]] == ["host", "kamos"]

    drink_client_id = str(uuid.uuid4())
    shared = client.post(
        "/v1/party-evenings/PRAH24/drinks",
        data={"client_id": drink_client_id, "beer_name": "Plzeň", "quantity": 2},
        format="json",
        **_auth(friend_token),
    )
    assert shared.status_code == status.HTTP_201_CREATED

    detail = client.get("/v1/party-evenings/PRAH24", **_auth(friend_token))
    assert detail.status_code == status.HTTP_200_OK
    events = detail.json()["events"]
    assert [event["at"] for event in events] == sorted(event["at"] for event in events)
    assert [event["kind"] for event in events].count("joined") == 2
    assert events[-1]["kind"] == "drink"
    assert events[-1]["beer_name"] == "Plzeň"
    assert events[-1]["quantity"] == 2
    assert PartyEveningDrink.objects.count() == 1

    # Retrying an offline write is idempotent and does not duplicate the shared drink.
    retry = client.post(
        "/v1/party-evenings/PRAH24/drinks",
        data={"client_id": drink_client_id, "beer_name": "Plzeň", "quantity": 2},
        format="json",
        **_auth(friend_token),
    )
    assert retry.status_code == status.HTTP_200_OK
    assert retry.json()["created"] is False
    assert PartyEveningDrink.objects.count() == 1


@pytest.mark.django_db
def test_drink_sharing_disabled_blocks_legacy_write_without_blocking_membership(client):
    host_token, _host = _register(client, "host")
    member_token, member = _register(client, "soukromy")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED

    member.share_drinks_with_parta = False
    member.save(update_fields=["share_drinks_with_parta"])
    joined = client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token))
    assert joined.status_code == status.HTTP_200_OK
    assert [item["nickname"] for item in joined.json()["members"]] == [
        "host",
        "soukromy",
    ]

    denied = client.post(
        "/v1/party-evenings/PRAH24/drinks",
        data={
            "client_id": str(uuid.uuid4()),
            "beer_name": "Soukromá Plzeň",
            "quantity": 2,
        },
        format="json",
        **_auth(member_token),
    )

    assert denied.status_code == status.HTTP_409_CONFLICT
    assert denied.json() == {
        "detail": "Turn on drink sharing before sharing a drink.",
        "code": "drink_sharing_disabled",
    }
    assert PartyEveningDrink.objects.filter(account=member).count() == 0


@pytest.mark.django_db
def test_opt_out_hides_preexisting_legacy_and_diary_drinks_from_other_members(client):
    host_token, host = _register(client, "host")
    member_token, member = _register(client, "soukromy")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    evening = PartyEvening.objects.get(join_code="PRAH24")
    PartyEveningDrink.objects.create(
        evening=evening,
        account=member,
        client_id=uuid.uuid4(),
        beer_name="Legacy Plzeň",
    )
    DrinkLog.objects.create(
        party_evening=evening,
        account=member,
        client_id=uuid.uuid4(),
        beer_name="Deníkový Kozel",
        drank_at=timezone.now(),
    )

    before = client.get("/v1/party-evenings/PRAH24", **_auth(host_token)).json()
    assert [event["beer_name"] for event in before["events"] if event["kind"] == "drink"] == [
        "Legacy Plzeň",
        "Deníkový Kozel",
    ]

    member.share_drinks_with_parta = False
    member.save(update_fields=["share_drinks_with_parta"])

    host_detail = client.get("/v1/party-evenings/PRAH24", **_auth(host_token)).json()
    assert [event for event in host_detail["events"] if event["kind"] == "drink"] == []
    owner_detail = client.get("/v1/party-evenings/PRAH24", **_auth(member_token)).json()
    assert {
        event["beer_name"] for event in owner_detail["events"] if event["kind"] == "drink"
    } == {"Legacy Plzeň", "Deníkový Kozel"}
    assert PartyEveningDrink.objects.filter(account=member).count() == 1
    assert DrinkLog.objects.filter(account=member, party_evening=evening).count() == 1


@pytest.mark.django_db
def test_stranger_join_creates_membership_and_no_relationship(client):
    """A join code admits you to the table, not into somebody's friend list."""

    host_token, host = _register(client, "host")
    stranger_token, stranger = _register(client, "cizi")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED

    joined = client.post("/v1/party-evenings/PRAH24/join", **_auth(stranger_token))
    assert joined.status_code == status.HTTP_200_OK
    assert [member["nickname"] for member in joined.json()["members"]] == ["host", "cizi"]

    membership = PartyEveningMember.objects.get(
        evening=PartyEvening.objects.get(join_code="PRAH24"), account=stranger
    )
    assert membership.active is True
    assert Friendship.objects.count() == 0

    foreign_end = client.post("/v1/party-evenings/PRAH24/end", **_auth(stranger_token))
    assert foreign_end.status_code == status.HTTP_404_NOT_FOUND
    assert PartyEvening.objects.get().active is True

    ended = client.post("/v1/party-evenings/PRAH24/end", **_auth(host_token))
    assert ended.status_code == status.HTTP_200_OK
    assert ended.json()["active"] is False
    assert ended.json()["ended_at"] is not None
    assert client.get("/v1/party-evenings", **_auth(host_token)).json()["evening"] is None


@pytest.mark.django_db
@pytest.mark.parametrize("reverse", [False, True])
def test_existing_pending_request_survives_join_in_either_direction(client, reverse):
    """Joining never touches a friend request — not even the one pointing at you."""

    host_token, host = _register(client, "host")
    joiner_token, joiner = _register(client, "novy")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    requester, recipient = (joiner, host) if reverse else (host, joiner)
    pending = Friendship.objects.create(
        requester=requester,
        recipient=recipient,
        status=Friendship.Status.PENDING,
    )
    old_requested_at = timezone.now() - timedelta(days=1)
    Friendship.objects.filter(pk=pending.pk).update(requested_at=old_requested_at)

    joined = client.post("/v1/party-evenings/PRAH24/join", **_auth(joiner_token))

    assert joined.status_code == status.HTTP_200_OK
    pending.refresh_from_db()
    assert pending.status == Friendship.Status.PENDING
    assert pending.requester_id == requester.id
    assert pending.recipient_id == recipient.id
    assert pending.requested_at == old_requested_at
    assert pending.responded_at is None
    assert Friendship.objects.count() == 1


@pytest.mark.django_db
def test_existing_accepted_friendship_stays_untouched_after_join(client):
    host_token, host = _register(client, "host")
    joiner_token, joiner = _register(client, "novy")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    accepted = Friendship.objects.create(
        requester=host,
        recipient=joiner,
        status=Friendship.Status.ACCEPTED,
        responded_at=timezone.now(),
    )

    joined = client.post("/v1/party-evenings/PRAH24/join", **_auth(joiner_token))

    assert joined.status_code == status.HTTP_200_OK
    accepted.refresh_from_db()
    assert accepted.status == Friendship.Status.ACCEPTED
    assert accepted.requester_id == host.id
    assert accepted.recipient_id == joiner.id
    assert accepted.responded_at is not None
    assert Friendship.objects.count() == 1


@pytest.mark.django_db
def test_three_person_table_never_creates_relationship_rows(client):
    host_token, host = _register(client, "host")
    first_token, first = _register(client, "prvni")
    second_token, second = _register(client, "druhy")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    pending = Friendship.objects.create(
        requester=host,
        recipient=first,
        status=Friendship.Status.PENDING,
    )
    old_requested_at = timezone.now() - timedelta(days=1)
    Friendship.objects.filter(pk=pending.pk).update(requested_at=old_requested_at)

    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(first_token)).status_code == 200
    pending.refresh_from_db()
    assert pending.status == Friendship.Status.PENDING
    assert pending.requester_id == host.id
    assert pending.recipient_id == first.id
    assert pending.requested_at == old_requested_at
    assert pending.responded_at is None

    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(second_token)).status_code == 200

    # The table grows by memberships only; relationships stay untouched.
    assert PartyEveningMember.objects.filter(evening__join_code="PRAH24", active=True).count() == 3
    assert Friendship.objects.count() == 1

    replayed = client.post("/v1/party-evenings/PRAH24/join", **_auth(second_token))
    assert replayed.status_code == status.HTTP_200_OK
    assert Friendship.objects.count() == 1


@pytest.mark.django_db
def test_join_is_bounded_and_creates_no_relationship_debris(client, monkeypatch):
    host_token, host = _register(client, "host")
    first_token, _first = _register(client, "first")
    second_token, _second = _register(client, "second")
    overflow_token, overflow = _register(client, "overflow")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(first_token)).status_code == 200
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(second_token)).status_code == 200

    monkeypatch.setattr(party_views, "PARTY_EVENING_MAX_MEMBERS", 3)
    with CaptureQueriesContext(connection) as captured:
        response = client.post(
            "/v1/party-evenings/PRAH24/join",
            **_auth(overflow_token),
        )

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "party_full"
    assert not PartyEveningMember.objects.filter(account=overflow).exists()
    assert len(captured) <= 15
    # A full table must not leave any relationship debris behind either.
    assert not Friendship.objects.filter(Q(requester=overflow) | Q(recipient=overflow)).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("race", "expected_status", "expected_code"),
    [
        ("ended", status.HTTP_404_NOT_FOUND, "party_not_found"),
        ("host_removed", status.HTTP_404_NOT_FOUND, "party_not_found"),
        ("host_ghost", status.HTTP_409_CONFLICT, "ghost_mode"),
        ("member_ghost", status.HTTP_409_CONFLICT, "ghost_mode"),
    ],
)
def test_join_rechecks_evening_after_waiting_for_the_row_lock(
    client,
    monkeypatch,
    race,
    expected_status,
    expected_code,
):
    host_token, host = _register(client, "host")
    member_token, member = _register(client, "member")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED

    real_account_select_for_update = Account.objects.select_for_update
    real_evening_select_for_update = PartyEvening.objects.select_for_update
    ended_at = timezone.now()

    def change_account_before_lock(*args, **kwargs):
        if race == "host_ghost":
            Account.objects.filter(pk=host.pk).update(ghost_mode=True)
        elif race == "member_ghost":
            Account.objects.filter(pk=member.pk).update(ghost_mode=True)
        return real_account_select_for_update(*args, **kwargs)

    def change_evening_before_lock(*args, **kwargs):
        if race == "ended":
            PartyEvening.objects.filter(join_code="PRAH24").update(
                active=False,
                ended_at=ended_at,
            )
        elif race == "host_removed":
            PartyEvening.objects.filter(join_code="PRAH24").update(host=None)
        return real_evening_select_for_update(*args, **kwargs)

    monkeypatch.setattr(
        Account.objects,
        "select_for_update",
        change_account_before_lock,
    )
    monkeypatch.setattr(
        PartyEvening.objects,
        "select_for_update",
        change_evening_before_lock,
    )

    response = client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token))

    assert response.status_code == expected_status
    assert response.json()["code"] == expected_code
    assert not PartyEveningMember.objects.filter(account=member).exists()


@pytest.mark.django_db
def test_join_locks_accounts_before_the_evening(client, monkeypatch):
    host_token, _host = _register(client, "host")
    member_token, _member = _register(client, "member")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED

    lock_order: list[str] = []
    real_account_select_for_update = Account.objects.select_for_update
    real_evening_select_for_update = PartyEvening.objects.select_for_update

    def lock_accounts(*args, **kwargs):
        lock_order.append("account")
        return real_account_select_for_update(*args, **kwargs)

    def lock_evening(*args, **kwargs):
        lock_order.append("evening")
        return real_evening_select_for_update(*args, **kwargs)

    monkeypatch.setattr(Account.objects, "select_for_update", lock_accounts)
    monkeypatch.setattr(PartyEvening.objects, "select_for_update", lock_evening)

    response = client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token))

    assert response.status_code == status.HTTP_200_OK
    assert lock_order == ["account", "evening"]


@pytest.mark.django_db
def test_join_preserves_declines_and_skips_blocked_members(client):
    host_token, host = _register(client, "host")
    declined_token, declined_peer = _register(client, "odmitnuty")
    blocked_token, blocked_peer = _register(client, "blokovany")
    joiner_token, joiner = _register(client, "novy")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(declined_token)).status_code == 200
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(blocked_token)).status_code == 200

    declined = Friendship.objects.create(
        requester=joiner,
        recipient=declined_peer,
        status=Friendship.Status.DECLINED,
        responded_at=timezone.now(),
    )
    FriendBlock.objects.create(blocker=blocked_peer, blocked=joiner)

    joined = client.post("/v1/party-evenings/PRAH24/join", **_auth(joiner_token))

    assert joined.status_code == status.HTTP_200_OK
    declined.refresh_from_db()
    assert declined.status == Friendship.Status.DECLINED
    assert declined.responded_at is not None
    assert declined.requester_id == joiner.id
    assert not Friendship.objects.filter(
        Q(requester=joiner, recipient=blocked_peer)
        | Q(requester=blocked_peer, recipient=joiner)
    ).exists()
    assert not Friendship.objects.filter(
        Q(requester=joiner, recipient=host) | Q(requester=host, recipient=joiner)
    ).exists()
    assert PartyEveningMember.objects.filter(account=joiner, active=True).exists()


@pytest.mark.django_db
def test_join_is_a_membership_only_contract(client):
    host_token, _host = _register(client, "host")
    member_token, member = _register(client, "kamos")
    rejoiner_token, rejoiner = _register(client, "navstevnik")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED

    joined = client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token))

    assert joined.status_code == status.HTTP_200_OK
    assert PartyEveningMember.objects.filter(account=member, active=True).exists()
    assert Friendship.objects.count() == 0

    # Rejoining after leaving stays a pure membership operation too.
    assert (
        client.delete("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    )
    rejoined = client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token))
    assert rejoined.status_code == status.HTTP_200_OK
    assert (
        PartyEveningMember.objects.filter(account=member, active=True).count() == 1
    )
    assert Friendship.objects.count() == 0

    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(rejoiner_token)).status_code == 200
    assert PartyEveningMember.objects.filter(account=rejoiner, active=True).exists()
    assert Friendship.objects.count() == 0


@pytest.mark.django_db
def test_create_accepts_join_code_from_released_clients(client):
    host_token, _host = _register(client, "host")

    response = _create(client, host_token, code="STUL24")

    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["join_code"] == "STUL24"
    assert PartyEvening.objects.filter(join_code="STUL24").exists()
    assert PartyEveningCode.objects.filter(
        join_code="STUL24",
        evening__join_code="STUL24",
    ).exists()


@pytest.mark.django_db(transaction=True)
def test_merged_evening_codes_keep_end_and_leave_intents_stable(client):
    source_token, source = _register(client, "source-host")
    target_token, target = _register(client, "target-host")
    leave_before_token, leave_before = _register(client, "leave-before")
    leave_after_token, leave_after = _register(client, "leave-after")
    replacement_token, _replacement = _register(client, "replacement-host")
    shared_client_id = uuid.uuid4()

    def create_duplicate(token: str, code: str):
        return client.post(
            "/v1/party-evenings",
            data={
                "client_id": str(shared_client_id),
                "join_code": code,
                "pub_name": "Duplicitní offline stůl",
                "pub_city": "Praha",
            },
            format="json",
            **_auth(token),
        )

    assert create_duplicate(source_token, "SRCA23").status_code == 201
    assert create_duplicate(target_token, "TGTA23").status_code == 201
    source_evening = PartyEvening.objects.get(join_code="SRCA23")
    target_evening = PartyEvening.objects.get(join_code="TGTA23")
    joined_at = timezone.now() - timedelta(minutes=5)
    for account in (leave_before, leave_after):
        PartyEveningMember.objects.create(
            evening=source_evening,
            account=account,
            joined_at=joined_at + timedelta(minutes=1),
        )
        PartyEveningMember.objects.create(
            evening=target_evening,
            account=account,
            joined_at=joined_at,
        )

    left = client.delete(
        "/v1/party-evenings/SRCA23/join",
        **_auth(leave_before_token),
    )
    ended = client.post(
        "/v1/party-evenings/SRCA23/end",
        **_auth(source_token),
    )
    assert left.status_code == status.HTTP_200_OK
    assert left.json() == {"left": True}
    assert ended.status_code == status.HTTP_200_OK

    with transaction.atomic():
        accounts._merge_anonymous_account(source, target)

    target_evening.refresh_from_db()
    assert target_evening.active is False
    assert PartyEveningCode.objects.get(join_code="SRCA23").evening_id == target_evening.pk
    assert PartyEveningCode.objects.get(join_code="TGTA23").evening_id == target_evening.pk
    assert PartyEveningMember.objects.get(
        evening=target_evening,
        account=leave_before,
    ).active is False

    delayed_leave = client.delete(
        "/v1/party-evenings/SRCA23/join",
        **_auth(leave_after_token),
    )
    delayed_end = client.post(
        "/v1/party-evenings/SRCA23/end",
        **_auth(target_token),
    )
    reused_code = create_duplicate(replacement_token, "SRCA23")

    assert delayed_leave.status_code == status.HTTP_200_OK
    assert delayed_leave.json() == {"left": True}
    assert delayed_end.status_code == status.HTTP_200_OK
    assert delayed_end.json()["join_code"] == "TGTA23"
    assert reused_code.status_code == status.HTTP_409_CONFLICT
    assert reused_code.json()["code"] == "join_code_taken"
    assert not PartyEvening.objects.filter(join_code="SRCA23").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("forbidden", ["0", "1"])
def test_create_still_rejects_characters_outside_legacy_alphabet(client, forbidden):
    host_token, _host = _register(client, "host")

    response = _create(client, host_token, code=f"{forbidden}ABCDE")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "join_code" in response.json()
    assert PartyEvening.objects.count() == 0


@pytest.mark.django_db
def test_member_can_leave_without_ending_evening(client):
    host_token, host = _register(client, "host")
    friend_token, friend = _register(client, "kamos")
    _friend(host, friend)
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(friend_token)).status_code == 200
    logged = _log_drink(client, friend_token, "Plzeň", party_code="PRAH24")
    assert logged.status_code == status.HTTP_201_CREATED

    left = client.delete("/v1/party-evenings/PRAH24/join", **_auth(friend_token))
    assert left.status_code == status.HTTP_200_OK
    assert left.json() == {"left": True}
    assert PartyEvening.objects.get().active is True
    assert client.get("/v1/party-evenings/PRAH24", **_auth(friend_token)).status_code == 404

    # Released `members` remains the active roster, while the additive history
    # keeps the departed person's signed rows for everybody still at the table.
    host_detail = client.get("/v1/party-evenings/PRAH24", **_auth(host_token)).json()
    assert [member["nickname"] for member in host_detail["members"]] == ["host"]
    departed = next(
        participant
        for participant in host_detail["participants"]
        if participant["nickname"] == "kamos"
    )
    assert departed["active"] is False
    assert departed["left_at"] is not None
    assert [
        event["account"]["nickname"] for event in host_detail["events"] if event["kind"] == "drink"
    ] == ["kamos"]
    # `left` lives in the new forward-compatible record timeline; old clients
    # only know joined|drink and would otherwise parse it as another join.
    record = client.get("/v1/party-evenings/PRAH24/record", **_auth(host_token)).json()
    assert any(
        event["kind"] == "left" and event["account"]["nickname"] == "kamos"
        for event in record["events"]
    )


@pytest.mark.django_db
def test_leave_retries_instead_of_losing_a_membership_moved_by_account_merge(
    client,
    monkeypatch,
):
    host_token, _host = _register(client, "host")
    member_token, member = _register(client, "anonymous")
    _target_token, target = _register(client, "signed-in")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200

    original_select_for_update = Account.objects.select_for_update
    moved = False

    def merge_before_leave_lock(*args, **kwargs):
        nonlocal moved
        if not moved:
            moved = True
            PartyEveningMember.objects.filter(account=member).update(account=target)
            member.delete()
        return original_select_for_update(*args, **kwargs)

    monkeypatch.setattr(Account.objects, "select_for_update", merge_before_leave_lock)

    response = client.delete("/v1/party-evenings/PRAH24/join", **_auth(member_token))

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["code"] == "auth"
    assert PartyEveningMember.objects.get(account=target).active is True


@pytest.mark.django_db
def test_ghost_mode_blocks_create_join_and_explicit_drink_share(client):
    host_token, host = _register(client, "host")
    friend_token, friend = _register(client, "kamos")
    _friend(host, friend)

    host.ghost_mode = True
    host.save(update_fields=["ghost_mode"])
    denied_create = _create(client, host_token)
    assert denied_create.status_code == status.HTTP_409_CONFLICT
    assert denied_create.json()["code"] == "ghost_mode"

    host.ghost_mode = False
    host.save(update_fields=["ghost_mode"])
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED

    friend.ghost_mode = True
    friend.save(update_fields=["ghost_mode"])
    denied_join = client.post("/v1/party-evenings/PRAH24/join", **_auth(friend_token))
    assert denied_join.status_code == status.HTTP_409_CONFLICT
    assert denied_join.json()["code"] == "ghost_mode"

    friend.ghost_mode = False
    friend.save(update_fields=["ghost_mode"])
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(friend_token)).status_code == 200
    friend.ghost_mode = True
    friend.save(update_fields=["ghost_mode"])
    denied_drink = client.post(
        "/v1/party-evenings/PRAH24/drinks",
        data={"client_id": str(uuid.uuid4()), "beer_name": "Kozel"},
        format="json",
        **_auth(friend_token),
    )
    assert denied_drink.status_code == status.HTTP_409_CONFLICT
    assert denied_drink.json()["code"] == "party_not_active"
    assert client.get("/v1/party-evenings/PRAH24", **_auth(friend_token)).status_code == 404

    host_view = client.get("/v1/party-evenings/PRAH24", **_auth(host_token))
    assert [member["nickname"] for member in host_view.json()["members"]] == ["host"]


@pytest.mark.django_db
def test_create_rechecks_account_after_delete_wins_the_row_lock(client, monkeypatch):
    token, host = _register(client, "host")
    real_select_for_update = Account.objects.select_for_update

    def delete_before_lock(*args, **kwargs):
        # Authentication already accepted the token, then account deletion wins
        # the Account lock and commits before this request acquires it.
        Account.objects.filter(pk=host.pk).update(
            status=Account.Status.PENDING_DELETION,
            deleted_at=timezone.now(),
        )
        return real_select_for_update(*args, **kwargs)

    monkeypatch.setattr(Account.objects, "select_for_update", delete_before_lock)

    denied = _create(client, token)

    assert denied.status_code == status.HTTP_409_CONFLICT
    assert denied.json()["code"] == "auth"
    assert not PartyEvening.objects.exists()
    assert not PartyEveningMember.objects.exists()


@pytest.mark.django_db
def test_block_revokes_access_but_friendship_is_not_required(client):
    host_token, host = _register(client, "host")
    friend_token, friend = _register(client, "kamos")
    friendship = Friendship.objects.create(
        requester=host,
        recipient=friend,
        status=Friendship.Status.ACCEPTED,
    )
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(friend_token)).status_code == 200

    FriendBlock.objects.create(blocker=host, blocked=friend)
    assert client.get("/v1/party-evenings/PRAH24", **_auth(friend_token)).status_code == 404
    denied_share = client.post(
        "/v1/party-evenings/PRAH24/drinks",
        data={"client_id": str(uuid.uuid4()), "beer_name": "Kozel"},
        format="json",
        **_auth(friend_token),
    )
    assert denied_share.status_code == status.HTTP_409_CONFLICT
    assert [
        member["nickname"]
        for member in client.get("/v1/party-evenings/PRAH24", **_auth(host_token)).json()["members"]
    ] == ["host"]

    FriendBlock.objects.all().delete()
    friendship.status = Friendship.Status.DECLINED
    friendship.save(update_fields=["status"])
    restored = client.get("/v1/party-evenings/PRAH24", **_auth(friend_token))
    assert restored.status_code == status.HTTP_200_OK
    assert [member["nickname"] for member in restored.json()["members"]] == ["host", "kamos"]


@pytest.mark.django_db
def test_blocked_account_cannot_join_but_can_leave_an_existing_membership(client):
    host_token, host = _register(client, "host")
    member_token, member = _register(client, "member")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200

    FriendBlock.objects.create(blocker=member, blocked=host)
    assert client.get("/v1/party-evenings/PRAH24", **_auth(member_token)).status_code == 404

    left = client.delete("/v1/party-evenings/PRAH24/join", **_auth(member_token))
    assert left.status_code == status.HTTP_200_OK
    assert left.json() == {"left": True}
    assert PartyEveningMember.objects.get(account=member).active is False

    FriendBlock.objects.all().delete()
    denied_host_token, denied_host = _register(client, "denied-host")
    assert _create(client, denied_host_token, code="DRUH24").status_code == 201
    FriendBlock.objects.create(blocker=denied_host, blocked=member)
    denied = client.post("/v1/party-evenings/DRUH24/join", **_auth(member_token))
    assert denied.status_code == status.HTTP_403_FORBIDDEN
    assert denied.json()["code"] == "party_blocked"


@pytest.mark.django_db
def test_pending_deletion_host_revokes_access_to_an_active_evening(client):
    host_token, host = _register(client, "host")
    member_token, _member = _register(client, "member")
    stranger_token, _stranger = _register(client, "stranger")
    assert _create(client, host_token).status_code == status.HTTP_201_CREATED
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200

    Account.objects.filter(pk=host.pk).update(status=Account.Status.PENDING_DELETION)

    assert PartyEvening.objects.get(join_code="PRAH24").active is True
    assert client.get("/v1/party-evenings/PRAH24", **_auth(member_token)).status_code == 404
    assert client.get("/v1/party-evenings/PRAH24/record", **_auth(member_token)).status_code == 404
    assert client.get("/v1/party-evenings/PRAH24/games", **_auth(member_token)).status_code == 404
    assert client.get("/v1/party-evenings", **_auth(member_token)).json()["evening"] is None
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(stranger_token)).status_code == 404


@pytest.mark.django_db
def test_host_cannot_start_two_active_evenings(client):
    token, _host = _register(client, "host")
    assert _create(client, token, code="PRAH24").status_code == status.HTTP_201_CREATED

    second = _create(client, token, code="DRUHY2")
    assert second.status_code == status.HTTP_409_CONFLICT
    assert second.json()["code"] == "active_party_exists"
    assert PartyEvening.objects.count() == 1


@pytest.mark.django_db
def test_member_cannot_join_or_host_two_active_evenings(client):
    first_host_token, first_host = _register(client, "first-host")
    second_host_token, second_host = _register(client, "second-host")
    member_token, member = _register(client, "member")
    _friend(first_host, member)
    _friend(second_host, member)
    assert _create(client, first_host_token, code="PRVA24").status_code == 201
    assert _create(client, second_host_token, code="DRUHY2").status_code == 201
    assert client.post("/v1/party-evenings/PRVA24/join", **_auth(member_token)).status_code == 200

    second_join = client.post("/v1/party-evenings/DRUHY2/join", **_auth(member_token))
    assert second_join.status_code == status.HTTP_409_CONFLICT
    assert second_join.json()["code"] == "active_party_membership_exists"
    assert PartyEveningMember.objects.filter(account=member, active=True).count() == 1

    hosted = _create(client, member_token, code="HRAJ33")
    assert hosted.status_code == status.HTTP_409_CONFLICT
    assert hosted.json()["code"] == "active_party_membership_exists"


@pytest.mark.django_db
def test_evening_serialization_query_count_does_not_scale_with_members(client):
    host_token, host = _register(client, "host")
    assert _create(client, host_token).status_code == 201
    evening = PartyEvening.objects.select_related("host").get()
    for index in range(8):
        _token, friend = _register(client, f"friend-{index}")
        _friend(host, friend)
        PartyEveningMember.objects.create(evening=evening, account=friend)

    with CaptureQueriesContext(connection) as queries:
        payload = _serialize_evening(evening, host)

    assert len(payload["members"]) == 9
    # Five, not four: the evening reads drinks from two sources now — the shared
    # table released apps write to, and the diary rows the current app tags.
    # Constant either way, which is what this test is about.
    assert len(queries) <= 5


@pytest.mark.django_db
def test_create_is_idempotent_and_current_endpoint_restores_evening(client):
    token, _host = _register(client, "host")
    client_id = str(uuid.uuid4())
    payload = {
        "client_id": client_id,
        "join_code": "PRAH24",
        "pub_name": "U Zlatého tygra",
    }
    first = client.post("/v1/party-evenings", data=payload, format="json", **_auth(token))
    second = client.post("/v1/party-evenings", data=payload, format="json", **_auth(token))
    assert first.status_code == status.HTTP_201_CREATED
    assert second.status_code == status.HTTP_200_OK
    assert PartyEvening.objects.count() == 1

    current = client.get("/v1/party-evenings", **_auth(token))
    assert current.status_code == status.HTTP_200_OK
    assert current.json()["evening"]["join_code"] == "PRAH24"


def _log_drink(client: APIClient, token: str, name: str, **extra):
    """A beer through the diary — the one place a beer is written."""
    return client.post(
        "/v1/drinks",
        data={
            "client_id": str(uuid.uuid4()),
            "name": "U Zlatého tygra",
            "lat": 50.0865,
            "lng": 14.4192,
            "beer": {"name": name, "price_czk": 55},
            **extra,
        },
        format="json",
        **_auth(token),
    )


@pytest.mark.django_db
def test_a_beer_logged_during_an_evening_shows_up_in_it_without_a_second_write(client):
    """
    One write, two readers.

    The beer goes into the diary exactly once, as it always has. The evening is
    a lens over that row — no `PartyEveningDrink`, which is what made the old
    version ask people to log every beer twice.
    """
    host_token, host = _register(client, "host")
    friend_token, friend = _register(client, "kamos")
    _friend(host, friend)
    _create(client, host_token)
    client.post("/v1/party-evenings/PRAH24/join", **_auth(friend_token))

    logged = _log_drink(client, friend_token, "Plzeň", party_code="PRAH24")
    assert logged.status_code == status.HTTP_201_CREATED

    detail = client.get("/v1/party-evenings/PRAH24", **_auth(host_token)).json()
    drinks = [event for event in detail["events"] if event["kind"] == "drink"]
    assert [event["beer_name"] for event in drinks] == ["Pilsner Urquell"]
    assert drinks[0]["account"]["nickname"] == "kamos"
    # The shared table is a lens, not a second table.
    assert PartyEveningDrink.objects.count() == 0
    assert DrinkLog.objects.filter(account=friend).count() == 1


@pytest.mark.django_db
def test_a_code_that_no_longer_works_never_costs_you_the_beer(client):
    """
    The queue flushes when the signal comes back, which may be after closing
    time. A stale code must be ignored, never rejected — otherwise one ended
    evening jams every drink behind it.
    """
    host_token, host = _register(client, "host")
    _create(client, host_token)
    client.post("/v1/party-evenings/PRAH24/end", **_auth(host_token))
    evening = PartyEvening.objects.get()
    evening.ended_at = timezone.now() - timedelta(minutes=20)
    evening.started_at = evening.ended_at - timedelta(hours=2)
    evening.save(update_fields=["started_at", "ended_at"])
    PartyEveningMember.objects.filter(evening=evening, account=host).update(
        joined_at=evening.started_at
    )

    logged = _log_drink(client, host_token, "Kozel", party_code="PRAH24")
    assert logged.status_code == status.HTTP_201_CREATED
    # By account, not by name: the server canonicalises a beer name against the
    # brand catalogue, so "Kozel" comes back as "Velkopopovický Kozel".
    assert DrinkLog.objects.get(account=host).party_evening is None

    # And a code belonging to somebody else's table is the same non-event.
    stranger_token, stranger = _register(client, "cizi")
    other = _log_drink(client, stranger_token, "Radegast", party_code="PRAH24")
    assert other.status_code == status.HTTP_201_CREATED
    assert DrinkLog.objects.get(account=stranger).party_evening is None


@pytest.mark.django_db
def test_offline_drink_links_to_ended_evening_by_occurrence_time(client):
    host_token, _host = _register(client, "host")
    member_token, member = _register(client, "kamos")
    _create(client, host_token)
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    evening = PartyEvening.objects.get()
    evening.started_at = timezone.now() - timedelta(hours=2)
    evening.save(update_fields=["started_at"])
    membership = PartyEveningMember.objects.get(evening=evening, account=member)
    membership.joined_at = timezone.now() - timedelta(hours=1)
    membership.save(update_fields=["joined_at"])
    captured_at = timezone.now() - timedelta(minutes=30)

    assert client.post("/v1/party-evenings/PRAH24/end", **_auth(host_token)).status_code == 200
    logged = _log_drink(
        client,
        member_token,
        "Kozel",
        party_code="PRAH24",
        drank_at=captured_at.isoformat(),
    )

    assert logged.status_code == status.HTTP_201_CREATED, logged.content
    assert DrinkLog.objects.get(account=member).party_evening == evening
    evening.refresh_from_db()
    membership.refresh_from_db()
    assert evening.active is False
    assert membership.active is True


@pytest.mark.django_db
@pytest.mark.parametrize("guard", ["blocked", "member_ghost", "host_ghost", "host_deleted"])
def test_offline_party_link_honours_current_privacy_guards(client, guard):
    host_token, host = _register(client, "host")
    member_token, member = _register(client, "kamos")
    _create(client, host_token)
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    evening = PartyEvening.objects.get()
    evening.started_at = timezone.now() - timedelta(hours=2)
    evening.save(update_fields=["started_at"])
    PartyEveningMember.objects.filter(evening=evening).update(joined_at=evening.started_at)
    captured_at = timezone.now() - timedelta(minutes=30)
    assert client.post("/v1/party-evenings/PRAH24/end", **_auth(host_token)).status_code == 200

    if guard == "blocked":
        FriendBlock.objects.create(blocker=host, blocked=member)
    elif guard == "member_ghost":
        member.ghost_mode = True
        member.save(update_fields=["ghost_mode"])
    elif guard == "host_ghost":
        host.ghost_mode = True
        host.save(update_fields=["ghost_mode"])
    else:
        host.status = Account.Status.PENDING_DELETION
        host.save(update_fields=["status"])

    logged = _log_drink(
        client,
        member_token,
        "Kozel",
        party_code="PRAH24",
        drank_at=captured_at.isoformat(),
    )

    assert logged.status_code == status.HTTP_201_CREATED, logged.content
    assert DrinkLog.objects.get(account=member).party_evening is None


@pytest.mark.django_db
def test_departed_member_cannot_back_link_new_drink(client):
    host_token, _host = _register(client, "host")
    member_token, member = _register(client, "odesel")
    _create(client, host_token)
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    evening = PartyEvening.objects.get()
    evening.started_at = timezone.now() - timedelta(hours=1)
    evening.save(update_fields=["started_at"])
    membership = PartyEveningMember.objects.get(evening=evening, account=member)
    membership.joined_at = evening.started_at
    membership.save(update_fields=["joined_at"])
    assert client.delete("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    membership.refresh_from_db()

    logged = _log_drink(
        client,
        member_token,
        "Radegast",
        party_code="PRAH24",
        drank_at=(membership.left_at + timedelta(seconds=1)).isoformat(),
    )

    assert logged.status_code == status.HTTP_201_CREATED, logged.content
    assert DrinkLog.objects.get(account=member).party_evening is None
    membership.refresh_from_db()
    assert membership.active is False
    assert membership.left_at is not None


@pytest.mark.django_db
def test_the_drink_feed_toggle_keeps_the_glass_private(client):
    """
    Joining a table shares that you are there, not what is in your glass.

    `share_drinks_with_parta` says "friends may see my automatic drink feed", and
    tagging every beer with an evening is exactly that feed. Off means the beer
    is logged and simply never linked.
    """
    host_token, host = _register(client, "host")
    friend_token, friend = _register(client, "kamos")
    _friend(host, friend)
    _create(client, host_token)
    client.post("/v1/party-evenings/PRAH24/join", **_auth(friend_token))
    friend.share_drinks_with_parta = False
    friend.save(update_fields=["share_drinks_with_parta"])

    _log_drink(client, friend_token, "Plzeň", party_code="PRAH24")

    detail = client.get("/v1/party-evenings/PRAH24", **_auth(host_token)).json()
    assert [event for event in detail["events"] if event["kind"] == "drink"] == []
    assert DrinkLog.objects.filter(account=friend).count() == 1


@pytest.mark.django_db
def test_moved_drink_keeps_its_evening_only_inside_the_members_window(client):
    host_token, _host = _register(client, "host")
    member_token, member = _register(client, "kamos")
    _create(client, host_token)
    assert client.post("/v1/party-evenings/PRAH24/join", **_auth(member_token)).status_code == 200
    evening = PartyEvening.objects.get()
    evening.started_at = timezone.now() - timedelta(hours=3)
    evening.save(update_fields=["started_at"])
    membership = PartyEveningMember.objects.get(evening=evening, account=member)
    membership.joined_at = timezone.now() - timedelta(hours=2)
    membership.save(update_fields=["joined_at"])
    logged = _log_drink(
        client,
        member_token,
        "Kozel",
        party_code="PRAH24",
        drank_at=(timezone.now() - timedelta(hours=1)).isoformat(),
    )
    assert logged.status_code == status.HTTP_201_CREATED, logged.content
    drink = DrinkLog.objects.get(account=member)
    assert drink.party_evening == evening

    def patch(body: dict) -> DrinkLog:
        response = client.patch(
            f"/v1/drinks/{drink.client_id}", data=body, format="json", **_auth(member_token)
        )
        assert response.status_code == status.HTTP_200_OK, response.content
        drink.refresh_from_db()
        return drink

    inside = (membership.joined_at + timedelta(minutes=5)).isoformat()
    assert patch({"drank_at": inside}).party_evening == evening
    assert patch({"name": "Lokál Dlouhá", "lat": 50.0905, "lng": 14.4268}).party_evening == evening
    before_joining = (membership.joined_at - timedelta(minutes=30)).isoformat()
    assert patch({"drank_at": before_joining}).party_evening is None
    assert patch({"drank_at": inside}).party_evening is None
