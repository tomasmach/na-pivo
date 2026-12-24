from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from django.db import connection
from django.test import RequestFactory
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework.throttling import ScopedRateThrottle

from pubs.api.party_views import _stream_handshake
from pubs.models import ApiRateLimitBucket


@pytest.mark.django_db
def test_throttle_survives_process_local_cache_reset(monkeypatch) -> None:
    rates = dict(ScopedRateThrottle.THROTTLE_RATES)
    rates["account"] = "1/min"
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", rates)
    client = APIClient()

    first = client.post(
        "/v1/account",
        data={"device_id": str(uuid.uuid4())},
        format="json",
        REMOTE_ADDR="192.0.2.10",
    )
    second = client.post(
        "/v1/account",
        data={"device_id": str(uuid.uuid4())},
        format="json",
        REMOTE_ADDR="192.0.2.10",
    )

    assert first.status_code == status.HTTP_201_CREATED
    assert second.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert int(second["Retry-After"]) > 0
    assert ApiRateLimitBucket.objects.get().request_count == 1


@pytest.mark.django_db
def test_sse_charges_one_shared_token_per_handshake(monkeypatch) -> None:
    rates = dict(ScopedRateThrottle.THROTTLE_RATES)
    rates["friends"] = "1/min"
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", rates)
    registered = APIClient().post(
        "/v1/account",
        data={"device_id": str(uuid.uuid4())},
        format="json",
        REMOTE_ADDR="192.0.2.20",
    ).json()
    request = RequestFactory().get(
        "/v1/party-evenings/PRAH24/games/stream",
        HTTP_AUTHORIZATION=f"Bearer {registered['token']}",
        REMOTE_ADDR="192.0.2.20",
    )

    account, retry_after = _stream_handshake(request)
    same_account, throttled_retry_after = _stream_handshake(request)

    assert account is not None
    assert same_account == account
    assert retry_after is None
    assert throttled_retry_after is not None
    assert throttled_retry_after > 0
    assert ApiRateLimitBucket.objects.get(scope="friends").request_count == 1


@pytest.mark.django_db
def test_zero_rate_denies_the_first_request_without_creating_a_bucket(monkeypatch) -> None:
    rates = dict(ScopedRateThrottle.THROTTLE_RATES)
    rates["account"] = "0/min"
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", rates)

    response = APIClient().post(
        "/v1/account",
        data={"device_id": str(uuid.uuid4())},
        format="json",
        REMOTE_ADDR="192.0.2.30",
    )

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert ApiRateLimitBucket.objects.count() == 0


@pytest.mark.django_db
def test_retry_after_rounds_up_the_remaining_fixed_window(monkeypatch) -> None:
    rates = dict(ScopedRateThrottle.THROTTLE_RATES)
    rates["account"] = "1/min"
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", rates)
    client = APIClient()
    now = datetime(2026, 8, 21, 12, 0, 58, 900_000, tzinfo=UTC)

    with patch("pubs.api.throttling.timezone.now", return_value=now):
        first = client.post(
            "/v1/account",
            data={"device_id": str(uuid.uuid4())},
            format="json",
            REMOTE_ADDR="192.0.2.31",
        )
        second = client.post(
            "/v1/account",
            data={"device_id": str(uuid.uuid4())},
            format="json",
            REMOTE_ADDR="192.0.2.31",
        )

    assert first.status_code == status.HTTP_201_CREATED
    assert second.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert second["Retry-After"] == "2"


def test_sqlite_transactions_take_the_write_lock_first_and_wait_for_it() -> None:
    if connection.vendor != "sqlite":
        pytest.skip("SQLite dev reliability regression")

    options = connection.settings_dict["OPTIONS"]
    assert options["transaction_mode"] == "IMMEDIATE"
    assert options["timeout"] >= 5
