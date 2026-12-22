"""Moving Sign in with Apple users to another developer team, against a fake Apple."""

from __future__ import annotations

import io
import logging

import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.utils import timezone
from rest_framework.test import APIClient

from pubs import accounts, apple_transfer, oauth
from pubs.models import Account, AuthIdentity

pytestmark = pytest.mark.django_db

OLD_TEAM = "OLDTEAM001"
NEW_TEAM = "NEWTEAM002"
APP = "cz.test.app"
WEB = "cz.test.app.web"


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, headers: dict | None = None):
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def json(self) -> dict:
        if self._payload is None:
            raise ValueError
        return self._payload


class FakeApple:
    """Answers like Apple; ``script`` queues responses for one person ahead of the real one."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.script: dict[str, list[FakeResponse | BaseException]] = {}
        self.refuse_keys = False
        self.refuse_revoke = False
        self.new_emails: dict[str, str] = {}

    @property
    def people(self) -> list[str]:
        return [call.get("sub") or call["transfer_sub"] for call in self.calls]

    def post(self, url, *, data, headers=None, timeout=None):
        if url == oauth.APPLE_TOKEN_URL:
            if self.refuse_keys:
                return FakeResponse(400, {"error": "invalid_client"})
            if data["grant_type"] == "authorization_code":
                return FakeResponse(200, {"refresh_token": f"fresh-{data['code']}"})
            return FakeResponse(200, {"access_token": "secret-access", "expires_in": 3600})
        if url == oauth.APPLE_REVOKE_URL:
            return FakeResponse(400, {"error": "invalid_grant"}) if self.refuse_revoke else FakeResponse(200)
        assert url == oauth.APPLE_USER_MIGRATION_URL
        assert headers == {"Authorization": "Bearer secret-access"}
        self.calls.append(data)
        person = data.get("sub") or data["transfer_sub"]
        if self.script.get(person):
            answer = self.script[person].pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        if "sub" in data:
            return FakeResponse(200, {"transfer_sub": f"transfer-{person}"})
        answer = {"sub": person.replace("transfer-old", "new")}
        if person in self.new_emails:
            answer |= {"email": self.new_emails[person], "is_private_email": True}
        return FakeResponse(200, answer)


@pytest.fixture(autouse=True)
def apple(settings, monkeypatch):
    cache.clear()
    key = ec.generate_private_key(ec.SECP256R1())
    settings.APPLE_PRIVATE_KEY = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    settings.APPLE_KEY_ID = "KEY"
    settings.APPLE_TEAM_ID = OLD_TEAM
    settings.APPLE_CLIENT_ID = APP
    fake = FakeApple()
    monkeypatch.setattr(requests, "post", fake.post)
    return fake


@pytest.fixture(autouse=True)
def waits(monkeypatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(apple_transfer.time, "sleep", slept.append)
    return slept


def person(name: str, **fields) -> AuthIdentity:
    account = Account.objects.create(device_id=f"device-{name}", display_name=name)
    return AuthIdentity.objects.create(
        account=account,
        provider="apple",
        **{
            "subject": f"old-{name}",
            "email": f"{name}@privaterelay.appleid.com",
            "apple_refresh_token": f"stale-{name}",
            **fields,
        },
    )


def run(command: str, *args: str) -> str:
    """Run a command and prove that it prints and logs nothing private."""
    out = io.StringIO()
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append
    logging.getLogger().addHandler(handler)
    failure = None
    try:
        call_command(command, *args, stdout=out, stderr=out)
    except CommandError as exc:
        failure = exc
    finally:
        logging.getLogger().removeHandler(handler)
    text = "\n".join([out.getvalue(), str(failure or ""), *(r.getMessage() for r in records)])
    for private in ("old-", "new-", "transfer-", "@", "stale-", "fresh-", "secret-access"):
        assert private not in text
    if failure:
        raise failure
    return out.getvalue()


def generate(*args: str) -> str:
    return run("generate_apple_transfer_ids", "--target-team", NEW_TEAM, *args)


def exchange(*args: str) -> str:
    return run("exchange_apple_transfer_ids", *args)


def transferred(settings, *names: str) -> list[AuthIdentity]:
    identities = [person(name) for name in names]
    generate()
    settings.APPLE_TEAM_ID = NEW_TEAM
    return identities


def sign_in(monkeypatch, claims: dict, code: str = "code"):
    monkeypatch.setattr(oauth, "verify_apple_identity_token", lambda _token: claims)
    cache.clear()
    return APIClient().post(
        "/v1/auth/apple",
        data={"identity_token": "token", "authorization_code": code},
        format="json",
    )


def test_generate_stores_ids_once(apple):
    app_user, _ = person("a"), person("w", apple_client_id=WEB)
    google = AuthIdentity.objects.create(account=app_user.account, provider="google", subject="g")

    output = generate()

    assert "Done in this run: 2" in output and "Missing: 0" in output
    app_user.refresh_from_db()
    assert app_user.subject == "old-a"
    assert app_user.apple_team_id == OLD_TEAM
    assert app_user.apple_transfer_subject == "transfer-old-a"
    assert app_user.apple_transfer_team_id == NEW_TEAM
    assert [(call["client_id"], call["target"]) for call in apple.calls] == [
        (APP, NEW_TEAM),
        (WEB, NEW_TEAM),
    ]
    google.refresh_from_db()
    assert google.apple_team_id == google.apple_transfer_subject == ""

    apple.calls.clear()
    assert "Done in this run: 0" in generate()
    assert apple.calls == []


def test_refused_person_does_not_stop_the_others_and_is_retried(apple):
    refused, other = person("a"), person("b")
    apple.script["old-a"] = [FakeResponse(400, {"error": "invalid_request"})]

    output = generate()

    assert "Done in this run: 1" in output and "Missing: 1" in output
    assert "invalid_request: 1" in output and str(refused.account.public_id) in output
    other.refresh_from_db()
    assert other.apple_transfer_subject

    apple.calls.clear()
    assert "Missing: 0" in generate()
    assert apple.people == ["old-a"]


def test_rate_limit_waits_as_long_as_apple_asks(apple, waits):
    person("a")
    apple.script["old-a"] = [
        FakeResponse(429, headers={"Retry-After": "30"}),
        FakeResponse(503),
        requests.ConnectionError("https://old-a"),
    ]

    assert "Missing: 0" in generate()
    assert waits == [30, 2, 4]


@pytest.mark.parametrize(
    "outage",
    [
        {f"old-{name}": [FakeResponse(429)] * apple_transfer.MAX_ATTEMPTS for name in "bcd"},
        {"old-b": [KeyboardInterrupt()]},
    ],
)
def test_interrupted_run_continues_where_it_stopped(apple, outage):
    for name in "abcde":
        person(name)
    apple.script = outage

    with pytest.raises(CommandError):
        generate()
    assert AuthIdentity.objects.exclude(apple_transfer_subject="").count() == 1
    assert "old-e" not in apple.people

    apple.calls.clear()
    assert "Missing: 0" in generate()
    assert apple.people == ["old-b", "old-c", "old-d", "old-e"]


def test_wrong_keys_stop_before_anything_is_written(apple):
    identity = person("a")
    apple.refuse_keys = True

    with pytest.raises(CommandError, match="invalid_client"):
        generate()

    identity.refresh_from_db()
    assert identity.apple_team_id == identity.apple_transfer_subject == ""


def test_generate_refuses_the_team_it_runs_for():
    with pytest.raises(CommandError):
        run("generate_apple_transfer_ids", "--target-team", OLD_TEAM)


def test_dry_runs_write_nothing_and_send_nobody(apple, settings):
    identity = person("a")
    before = AuthIdentity.objects.filter(pk=identity.pk).values().get()
    assert "Missing: 1" in generate("--dry-run")
    assert AuthIdentity.objects.filter(pk=identity.pk).values().get() == before
    assert apple.calls == []

    generate()
    settings.APPLE_TEAM_ID = NEW_TEAM
    apple.calls.clear()
    before = AuthIdentity.objects.filter(pk=identity.pk).values().get()
    assert "Waiting for exchange: 1" in exchange("--dry-run")
    assert AuthIdentity.objects.filter(pk=identity.pk).values().get() == before
    assert apple.calls == []


def test_exchange_rewrites_identity_and_person_signs_in_to_the_same_account(
    apple, settings, monkeypatch
):
    hidden, public = transferred(settings, "a", "b")
    apple.new_emails["transfer-old-a"] = "New-Relay@privaterelay.appleid.com"
    apple.calls.clear()

    output = exchange()

    assert "Done in this run: 2" in output and "Belong to this team: 2" in output
    hidden.refresh_from_db()
    public.refresh_from_db()
    assert (hidden.subject, hidden.apple_team_id) == ("new-a", NEW_TEAM)
    assert hidden.email == "new-relay@privaterelay.appleid.com"
    assert public.email == "b@privaterelay.appleid.com"
    apple.calls.clear()
    assert "Done in this run: 0" in exchange()
    assert apple.calls == []

    response = sign_in(monkeypatch, {"sub": "new-a", "transfer_sub": "transfer-old-a"})
    assert response.status_code == 200
    assert response.json()["id"] == str(hidden.account.public_id)
    assert response.json()["created"] is False


def test_exchange_leaves_a_subject_that_already_has_another_account(apple, settings):
    (original,) = transferred(settings, "a")
    person("duplicate", subject="new-a", apple_team_id=NEW_TEAM)

    output = exchange()

    assert "subject_already_used: 1" in output and "Waiting for exchange: 1" in output
    original.refresh_from_db()
    assert original.subject == "old-a"


def test_sign_in_before_the_exchange_reaches_the_original_account(apple, settings, monkeypatch):
    (identity,) = transferred(settings, "a")

    response = sign_in(monkeypatch, {"sub": "new-a", "transfer_sub": "transfer-old-a"})

    assert response.status_code == 200
    assert response.json()["id"] == str(identity.account.public_id)
    identity.refresh_from_db()
    assert (identity.subject, identity.apple_team_id) == ("new-a", NEW_TEAM)
    assert identity.apple_refresh_token == "fresh-code"

    apple.calls.clear()
    assert "Belong to this team: 1" in exchange()
    assert apple.calls == []
    identity.refresh_from_db()
    assert identity.apple_refresh_token == "fresh-code"


@pytest.mark.parametrize("server_has_new_keys", [True, False])
def test_unmatched_person_gets_no_second_account(settings, monkeypatch, server_has_new_keys):
    person("a")
    generate()
    person("late", apple_team_id=OLD_TEAM)
    settings.APPLE_TEAM_ID = NEW_TEAM if server_has_new_keys else OLD_TEAM

    response = sign_in(monkeypatch, {"sub": "new-late", "transfer_sub": "transfer-old-late"})

    assert response.status_code == 409
    assert response.json()["code"] == "apple_transfer_pending"
    assert not AuthIdentity.objects.filter(subject="new-late").exists()


def test_returning_person_gets_an_account_once_everybody_is_matched(settings, monkeypatch):
    transferred(settings, "a")

    response = sign_in(monkeypatch, {"sub": "new-gone", "transfer_sub": "transfer-old-gone"})

    assert response.status_code == 200
    assert response.json()["created"] is True


def test_linking_apple_again_before_the_exchange_updates_the_identity(settings):
    (identity,) = transferred(settings, "a")

    linked = accounts.link_social(
        identity.account,
        provider="apple",
        claims={"sub": "new-a", "transfer_sub": "transfer-old-a"},
        apple_refresh_token="fresh",
    )

    assert linked.pk == identity.pk
    identity.refresh_from_db()
    assert (identity.subject, identity.apple_refresh_token) == ("new-a", "fresh")


@pytest.mark.parametrize("exchanged", [True, False])
def test_dead_token_of_the_previous_team_does_not_block_deletion(apple, settings, exchanged):
    (identity,) = transferred(settings, "a")
    if exchanged:
        exchange()
    apple.refuse_revoke = True
    Account.objects.filter(pk=identity.account_id).update(
        status=Account.Status.PENDING_DELETION, deleted_at=timezone.now()
    )

    call_command("purge_deleted_accounts", "--grace-days", "0", stdout=io.StringIO())

    assert not Account.objects.filter(pk=identity.account_id).exists()


def test_token_of_the_new_team_must_still_be_revoked(apple, settings, monkeypatch):
    (identity,) = transferred(settings, "a")
    exchange()
    sign_in(monkeypatch, {"sub": "new-a", "transfer_sub": "transfer-old-a"})
    apple.refuse_revoke = True
    Account.objects.filter(pk=identity.account_id).update(
        status=Account.Status.PENDING_DELETION, deleted_at=timezone.now()
    )

    call_command("purge_deleted_accounts", "--grace-days", "0", stdout=io.StringIO())

    assert Account.objects.filter(pk=identity.account_id).exists()
