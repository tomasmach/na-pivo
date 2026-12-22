"""Move Sign in with Apple users to another developer team during an app transfer.

Apple scopes the ``sub`` claim to a developer team, so a transfer gives everybody a new
one. The transferring team generates a transfer identifier per person, the recipient team
exchanges it for the new ``sub`` within 60 days of the transfer.

https://developer.apple.com/documentation/technotes/tn3159-migrating-sign-in-with-apple-users-for-an-app-transfer

Nothing here may put a subject, transfer identifier, e-mail or token into an exception
message, a log line or the command output.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import requests
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet

from pubs import oauth
from pubs.accounts import apple_token_is_from_previous_team, normalize_email
from pubs.models import AuthIdentity

HTTP_TIMEOUT_SEC = 15
MAX_ATTEMPTS = 5
MAX_RETRY_WAIT_SEC = 120
MAX_UNAVAILABLE_IN_A_ROW = 3
TOKEN_REFRESH_MARGIN_SEC = 300
MAX_IDENTIFIER_LENGTH = 255


class AppleTransferAbortedError(Exception):
    """The run cannot go on: wrong keys, or Apple is not answering."""


class AppleRejectedError(Exception):
    """Apple refused one person. ``code`` is Apple's error code and safe to print."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AppleUnavailableError(Exception):
    """Apple kept rate limiting, failing or not answering for one request."""


@dataclass
class TransferRun:
    done: int = 0
    errors: Counter[str] = field(default_factory=Counter)
    failed_accounts: list[tuple[str, str]] = field(default_factory=list)

    def fail(self, identity: AuthIdentity, code: str) -> None:
        self.errors[code] += 1
        self.failed_accounts.append((str(identity.account.public_id), code))


class AppleMigrationApi:
    """Apple's user migration endpoint, signed with the team keys from settings."""

    def __init__(self) -> None:
        self._access_tokens: dict[str, tuple[str, float]] = {}

    def verify_keys(self, client_ids: Iterable[str]) -> None:
        for client_id in client_ids:
            self._access_token(client_id)

    def migrate(self, client_id: str, params: dict[str, str]) -> dict:
        status, payload = self._migration_request(client_id, params)
        if status != 200 and payload.get("error") != "invalid_request":
            self._access_tokens.pop(client_id, None)
            status, payload = self._migration_request(client_id, params)
        if status == 200:
            return payload
        code = _error_code(payload, status)
        if code == "invalid_client":
            raise AppleTransferAbortedError(f"Apple refused the team keys for {client_id} ({code}).")
        raise AppleRejectedError(code)

    def _migration_request(self, client_id: str, params: dict[str, str]) -> tuple[int, dict]:
        return self._post(
            oauth.APPLE_USER_MIGRATION_URL,
            client_id,
            params,
            headers={"Authorization": f"Bearer {self._access_token(client_id)}"},
        )

    def _access_token(self, client_id: str) -> str:
        token, valid_until = self._access_tokens.get(client_id, ("", 0.0))
        if token and time.monotonic() < valid_until:
            return token
        try:
            status, payload = self._post(
                oauth.APPLE_TOKEN_URL,
                client_id,
                {"grant_type": "client_credentials", "scope": "user.migration"},
            )
        except AppleUnavailableError:
            raise AppleTransferAbortedError("Apple is not answering, try again later.") from None
        token = payload.get("access_token")
        if status != 200 or not isinstance(token, str) or not token:
            raise AppleTransferAbortedError(
                f"Apple refused the team keys for {client_id} ({_error_code(payload, status)})."
            )
        lifetime = payload.get("expires_in")
        lifetime = lifetime if isinstance(lifetime, int) else 3600
        self._access_tokens[client_id] = (
            token,
            time.monotonic() + max(lifetime - TOKEN_REFRESH_MARGIN_SEC, 0),
        )
        return token

    def _post(
        self,
        url: str,
        client_id: str,
        params: dict[str, str],
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        for attempt in range(MAX_ATTEMPTS):
            retry_after = ""
            try:
                response = requests.post(
                    url,
                    data={
                        **params,
                        "client_id": client_id,
                        "client_secret": self._client_secret(client_id),
                    },
                    headers=headers,
                    timeout=HTTP_TIMEOUT_SEC,
                )
            except requests.RequestException:
                pass
            else:
                if response.status_code != 429 and response.status_code < 500:
                    return response.status_code, _json_object(response)
                retry_after = response.headers.get("Retry-After", "")
            if attempt < MAX_ATTEMPTS - 1:
                wait = int(retry_after) if retry_after.isdecimal() else 2**attempt
                time.sleep(min(wait, MAX_RETRY_WAIT_SEC))
        raise AppleUnavailableError

    def _client_secret(self, client_id: str) -> str:
        try:
            return oauth._apple_client_secret(client_id)
        except oauth.OAuthError as exc:
            raise AppleTransferAbortedError(str(exc)) from None


def apple_identities() -> QuerySet[AuthIdentity]:
    return AuthIdentity.objects.filter(provider=AuthIdentity.Provider.APPLE)


def identities_of_this_team() -> QuerySet[AuthIdentity]:
    return apple_identities().filter(apple_team_id__in=["", settings.APPLE_TEAM_ID])


def identities_without_transfer_id(target_team: str) -> QuerySet[AuthIdentity]:
    has_transfer_id = Q(apple_transfer_team_id=target_team) & ~Q(apple_transfer_subject="")
    return identities_of_this_team().exclude(has_transfer_id)


def identities_to_exchange() -> QuerySet[AuthIdentity]:
    return (
        apple_identities()
        .filter(apple_transfer_team_id=settings.APPLE_TEAM_ID)
        .exclude(apple_transfer_subject="")
        .exclude(apple_team_id=settings.APPLE_TEAM_ID)
    )


def identities_stuck_with_other_team() -> QuerySet[AuthIdentity]:
    """People of another team without a transfer identifier for the team in settings."""
    return (
        apple_identities()
        .exclude(apple_team_id=settings.APPLE_TEAM_ID)
        .exclude(Q(apple_transfer_team_id=settings.APPLE_TEAM_ID) & ~Q(apple_transfer_subject=""))
    )


def generate_transfer_ids(
    run: TransferRun, api: AppleMigrationApi, *, target_team: str, limit: int | None = None
) -> None:
    api.verify_keys(client_ids(identities_without_transfer_id(target_team)))
    identities_of_this_team().filter(apple_team_id="").update(apple_team_id=settings.APPLE_TEAM_ID)

    def generate(identity: AuthIdentity) -> None:
        payload = api.migrate(
            _client_id(identity), {"sub": identity.subject, "target": target_team}
        )
        changes = {
            "apple_transfer_subject": _identifier(payload, "transfer_sub"),
            "apple_transfer_team_id": target_team,
        }
        if apple_token_is_from_previous_team(identity):
            changes["apple_refresh_token"] = ""
        apple_identities().filter(pk=identity.pk, subject=identity.subject).update(**changes)

    _for_each(run, identities_without_transfer_id(target_team), generate, limit)


def exchange_transfer_ids(
    run: TransferRun, api: AppleMigrationApi, *, limit: int | None = None
) -> None:
    api.verify_keys(client_ids(identities_to_exchange()))

    def exchange(identity: AuthIdentity) -> None:
        payload = api.migrate(
            _client_id(identity), {"transfer_sub": identity.apple_transfer_subject}
        )
        subject = _identifier(payload, "sub")
        changes = {"subject": subject, "apple_team_id": settings.APPLE_TEAM_ID}
        email = payload.get("email")
        if isinstance(email, str) and email:
            changes["email"] = normalize_email(email)
        if apple_identities().filter(subject=subject).exclude(pk=identity.pk).exists():
            raise AppleRejectedError("subject_already_used")
        try:
            with transaction.atomic():
                identities_to_exchange().filter(pk=identity.pk).update(**changes)
        except IntegrityError:
            raise AppleRejectedError("subject_already_used") from None

    _for_each(run, identities_to_exchange(), exchange, limit)


def client_ids(identities: QuerySet[AuthIdentity]) -> list[str]:
    stored = identities.order_by().values_list("apple_client_id", flat=True).distinct()
    return sorted({settings.APPLE_CLIENT_ID, *stored} - {""})


def _for_each(
    run: TransferRun,
    identities: QuerySet[AuthIdentity],
    step: Callable[[AuthIdentity], None],
    limit: int | None,
) -> None:
    unavailable_in_a_row = 0
    for pk in list(identities.order_by("pk").values_list("pk", flat=True)[:limit]):
        identity = identities.select_related("account").filter(pk=pk).first()
        if identity is None:
            continue
        try:
            step(identity)
        except AppleRejectedError as exc:
            run.fail(identity, exc.code)
        except AppleUnavailableError:
            run.fail(identity, "apple_unavailable")
            unavailable_in_a_row += 1
            if unavailable_in_a_row == MAX_UNAVAILABLE_IN_A_ROW:
                raise AppleTransferAbortedError("Apple is not answering, try again later.") from None
            continue
        else:
            run.done += 1
        unavailable_in_a_row = 0


def _client_id(identity: AuthIdentity) -> str:
    return identity.apple_client_id or settings.APPLE_CLIENT_ID


def _json_object(response: requests.Response) -> dict:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _error_code(payload: dict, status: int) -> str:
    code = payload.get("error")
    if isinstance(code, str) and code.isascii() and code.replace("_", "").isalpha():
        return code[:80]
    return f"http_{status}"


def _identifier(payload: dict, key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not 0 < len(value) <= MAX_IDENTIFIER_LENGTH:
        raise AppleRejectedError("unexpected_response")
    return value
