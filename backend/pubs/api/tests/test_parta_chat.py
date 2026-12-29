"""The Domluva of a ping or plan.

What hurts most if it breaks, first: somebody outside the invitation reading it,
blocked people reading each other, a retried send posting twice, and pushes going
to people who said no.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from pubs.admin_queue import remove_message
from pubs.models import (
    Account,
    ContentReport,
    FriendActivityMessage,
    FriendBlock,
    FriendPubActivity,
    Friendship,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def pushes(monkeypatch):
    sent = []

    def record(account_ids, title, body, data, *, category=None):
        sent.append({"to": sorted(account_ids), "title": str(title), "body": str(body), "data": data, "category": category})

    for module in ("views", "parta_views", "parta_chat"):
        monkeypatch.setattr(f"pubs.api.{module}._dispatch_friend_push", record)
    return sent


class Person:
    def __init__(self, nickname: str):
        self.client = APIClient()
        created = self.client.post("/v1/account", {"device_id": str(uuid.uuid4())}, format="json").json()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {created['token']}")
        self.account = Account.objects.get(public_id=created["id"])
        self.account.nickname = nickname
        self.account.save(update_fields=["nickname"])

    def ping(self, *, message="", recipients=None, name="U Hrocha", lat=50.0876) -> str:
        body = {"client_id": str(uuid.uuid4()), "name": name, "lat": lat, "lng": 14.4214, "message": message}
        if recipients is not None:
            body["recipient_ids"] = [str(r.account.public_id) for r in recipients]
        response = self.client.post("/v1/friends/pub-activity", body, format="json")
        assert response.status_code == status.HTTP_201_CREATED
        return response.json()["id"]

    def say(self, ping: str, body: str, client_id: str | None = None):
        return self.client.post(
            f"/v1/friends/pub-activity/{ping}/messages",
            {"client_id": client_id or str(uuid.uuid4()), "body": body},
            format="json",
        )

    def answer(self, ping: str, response: str, message: str = "", client_id: str | None = None):
        body = {"response": response}
        if message:
            body |= {"message": message, "message_client_id": client_id or str(uuid.uuid4())}
        return self.client.post(f"/v1/friends/pub-activity/{ping}/respond", body, format="json")

    def talk(self, ping: str):
        return self.client.get(f"/v1/friends/pub-activity/{ping}/messages")

    def patch(self, ping: str, **body):
        return self.client.patch(f"/v1/friends/pub-activity/{ping}/messages", body, format="json")

    def unread(self) -> int:
        return self.client.get("/v1/friends/live?view=badge").json()["unread_messages"]


@pytest.fixture
def party():
    """Klára is friends with everyone; Tonda and Marek know each other only through her."""
    klara, tonda, marek = Person("klara"), Person("tonda"), Person("marek")
    for friend in (tonda, marek):
        Friendship.objects.create(
            requester=klara.account, recipient=friend.account, status=Friendship.Status.ACCEPTED
        )
    return klara, tonda, marek


def _bodies(response) -> list[str]:
    return [m["body"] for m in response.json()["messages"]]


def test_everyone_invited_shares_one_talk_and_nobody_else_sees_it(party):
    klara, tonda, marek = party
    stranger = Person("cizinec")
    ping = klara.ping(recipients=[tonda])
    assert tonda.say(ping, "Kdo tam je?").status_code == status.HTTP_201_CREATED

    assert _bodies(klara.talk(ping)) == ["Kdo tam je?"]
    for outsider in (marek, stranger):
        assert outsider.talk(ping).status_code == status.HTTP_404_NOT_FOUND
        assert outsider.say(ping, "Já taky").status_code == status.HTTP_404_NOT_FOUND
        assert outsider.unread() == 0


def test_a_retried_message_is_kept_once_and_a_deleted_one_stays_deleted(party, pushes):
    klara, tonda, _ = party
    ping = klara.ping()
    pushes.clear()
    client_id = str(uuid.uuid4())
    first = tonda.say(ping, "Jdu", client_id)
    assert tonda.say(ping, "Jdu", client_id).status_code == status.HTTP_200_OK
    assert _bodies(klara.talk(ping)) == ["Jdu"]
    assert len(pushes) == 1

    message_id = first.json()["message"]["id"]
    assert klara.client.delete(f"/v1/friends/messages/{message_id}").json() == {"removed": False}
    assert tonda.client.delete(f"/v1/friends/messages/{message_id}").json() == {"removed": True}
    assert tonda.say(ping, "Jdu", client_id).status_code == status.HTTP_409_CONFLICT
    assert _bodies(klara.talk(ping)) == []


def test_an_answer_with_a_message_reaches_the_host_as_one_push(party, pushes):
    klara, tonda, marek = party
    ping = klara.ping(message="Držím stůl.")
    assert pushes[0]["body"] == "Držím stůl.\nU Hrocha"
    assert pushes[0]["category"] == "friend_invitation"
    marek.answer(ping, "maybe")
    pushes.clear()

    client_id = str(uuid.uuid4())
    assert tonda.answer(ping, "going", "Za 20 minut.", client_id).status_code == status.HTTP_200_OK
    assert [(p["to"], p["title"], p["body"]) for p in pushes] == [
        ([klara.account.id], "@tonda už jde za tebou", "Za 20 minut."),
        ([marek.account.id], "@tonda, U Hrocha", "Za 20 minut."),
    ]
    tonda.answer(ping, "going", "Za 20 minut.", client_id)
    assert len(pushes) == 2


def test_who_said_no_or_nothing_is_not_pushed_but_still_reads(party, pushes):
    klara, tonda, marek = party
    ping = klara.ping()
    tonda.answer(ping, "cant")
    pushes.clear()
    klara.say(ping, "Sedím vzadu.")
    assert pushes == []
    assert _bodies(tonda.talk(ping)) == ["Sedím vzadu."]
    # The number on the tab still tells whoever has not answered yet.
    assert (tonda.unread(), marek.unread()) == (0, 1)

    marek.say(ping, "Kdo přijde?")
    pushes.clear()
    klara.say(ping, "Zatím nikdo.")
    assert [p["to"] for p in pushes] == [[marek.account.id]]


def test_reading_clears_the_number_and_never_moves_back(party):
    klara, tonda, _ = party
    ping = klara.ping()
    ids = [klara.say(ping, text).json()["message"]["id"] for text in ("Jedna", "Dva")]
    assert tonda.unread() == 2
    assert tonda.patch(ping, read_message_id=ids[1]).json()["unread_messages"] == 0
    tonda.patch(ping, read_message_id=ids[0])
    assert tonda.unread() == 0


def test_a_muted_talk_neither_pushes_nor_counts(party, pushes):
    klara, tonda, _ = party
    ping = klara.ping()
    tonda.answer(ping, "going")
    tonda.patch(ping, muted=True)
    pushes.clear()
    klara.say(ping, "Haló")
    assert pushes == []
    assert tonda.unread() == 0
    assert tonda.client.get("/v1/friends/live").json()["active_friends"][0]["chat"]["unread"] == 1


def test_blocked_people_in_one_talk_do_not_read_or_push_each_other(party, pushes):
    klara, tonda, marek = party
    ping = klara.ping()
    marek.answer(ping, "going")
    FriendBlock.objects.create(blocker=tonda.account, blocked=marek.account)
    pushes.clear()
    tonda.say(ping, "Jdu")
    assert [p["to"] for p in pushes] == [[klara.account.id]]
    assert _bodies(marek.talk(ping)) == []
    assert marek.unread() == 0
    assert _bodies(klara.talk(ping)) == ["Jdu"]


def test_an_ended_ping_can_be_read_but_not_written(party):
    klara, tonda, _ = party
    ping = klara.ping()
    tonda.say(ping, "Jdu")
    klara.client.delete(f"/v1/friends/pub-activity/{ping}")
    talk = tonda.talk(ping).json()
    assert (talk["open"], talk["ended_by_host"], len(talk["messages"])) == (False, True, 1)
    refused = tonda.say(ping, "Haló?")
    assert (refused.status_code, refused.json()["code"]) == (status.HTTP_404_NOT_FOUND, "chat_ended")
    assert klara.unread() == 0

    FriendPubActivity.objects.filter(public_id=ping).update(active=True, expires_at=timezone.now() - timedelta(minutes=1))
    assert tonda.talk(ping).json()["ended_by_host"] is False


def test_a_ping_from_another_pub_starts_an_empty_talk(party):
    klara, tonda, _ = party
    ping = klara.ping()
    tonda.say(ping, "Jdu")
    klara.ping(name="U Jelínků", lat=50.0826)
    assert _bodies(tonda.talk(ping)) == []
    assert klara.unread() == 0


def test_an_invisible_author_is_asked_to_show_up_first(party):
    klara, tonda, _ = party
    ping = klara.ping()
    tonda.client.patch("/v1/friends/settings", {"ghost_mode": True}, format="json")
    assert tonda.say(ping, "Jdu").json()["code"] == "ghost_mode"
    assert tonda.answer(ping, "going", "Jdu").json()["code"] == "ghost_mode"
    assert tonda.answer(ping, "going").status_code == status.HTTP_200_OK


def test_my_export_holds_my_messages_only(party):
    klara, tonda, _ = party
    ping = klara.ping()
    klara.say(ping, "Sedím vzadu.")
    tonda.say(ping, "Jdu")
    export = tonda.client.get("/v1/account/export").json()
    assert [m["body"] for m in export["social"]["messages"]] == ["Jdu"]


def test_a_reported_message_can_be_hidden_by_the_admin(party):
    klara, tonda, marek = party
    ping = klara.ping()
    message = tonda.say(ping, "Sprostota").json()["message"]
    report = {"target_account_id": str(tonda.account.public_id), "reason": "other", "message_id": message["id"]}
    assert Person("cizinec").client.post("/v1/content-reports", report, format="json").status_code == status.HTTP_404_NOT_FOUND
    # Marek is not friends with Tonda; sharing the talk is what lets him report.
    assert marek.client.post("/v1/content-reports", report, format="json").status_code == status.HTTP_201_CREATED
    saved = ContentReport.objects.get()
    assert saved.target_snapshot["message"]["body"] == "Sprostota"
    assert remove_message(saved)
    assert _bodies(klara.talk(ping)) == []
    assert FriendActivityMessage.objects.get().is_removed
