from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.db import OperationalError, close_old_connections, connection
from django.test.utils import CaptureQueriesContext
from psycopg.errors import DeadlockDetected
from rest_framework import status
from rest_framework.test import APIClient

from pubs.api import views
from pubs.models import Account, AccountUsageStats, ClientEvent

_DEVICE_ID = "3f8b1c2e-4d5a-6789-0abc-def012345678"


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()
    yield
    cache.clear()


def _register(client: APIClient, device_id: str = _DEVICE_ID) -> str:
    resp = client.post("/v1/account", data={"device_id": device_id}, format="json")
    assert resp.status_code == status.HTTP_201_CREATED
    return resp.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("deleted", [True, False])
def test_event_authenticated_before_account_deletion_is_acknowledged_without_recreating_data(client, deleted):
    _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    client.force_authenticate(user=account)
    if deleted:
        Account.objects.filter(pk=account.pk).delete()
    else:
        Account.objects.filter(pk=account.pk).update(status=Account.Status.PENDING_DELETION)

    response = client.post("/v1/client-events", data={"event": "app_open"}, format="json")
    assert response.status_code == 202
    assert response.json() == {"accepted": True}
    assert ClientEvent.objects.count() == 0
    assert AccountUsageStats.objects.count() == 0


@pytest.mark.django_db
def test_stats_failure_rolls_back_event_before_a_retry(client, caplog):
    token = _register(client)
    with patch("pubs.api.views._update_usage_stats", side_effect=RuntimeError("private-error-value")):
        response = client.post(
            "/v1/client-events", data={"event": "app_open"}, format="json", **_auth(token),
        )
    assert response.status_code == 500
    assert ClientEvent.objects.count() == 0
    assert AccountUsageStats.objects.count() == 0
    assert "private-error-value" not in caplog.text

    retry = client.post("/v1/client-events", data={"event": "app_open"}, format="json", **_auth(token))
    assert retry.status_code == 202
    assert ClientEvent.objects.count() == 1
    assert AccountUsageStats.objects.get().app_open_count == 1


@pytest.mark.django_db(transaction=True)
def test_deadlock_reruns_event_transaction_without_duplicates(client):
    token = _register(client)
    real_update = views._update_usage_stats
    calls = 0

    def deadlock_after_writes(events):
        nonlocal calls
        calls += 1
        real_update(events)
        if calls == 1:
            exc = OperationalError("deadlock detected")
            exc.__cause__ = DeadlockDetected("deadlock detected")
            raise exc

    with patch("pubs.api.views._update_usage_stats", side_effect=deadlock_after_writes):
        response = client.post(
            "/v1/client-events", data={"event": "app_open"}, format="json", **_auth(token),
        )
    assert response.status_code == 202
    assert calls == 2
    assert ClientEvent.objects.count() == 1
    assert AccountUsageStats.objects.get().app_open_count == 1


@pytest.mark.django_db
@pytest.mark.parametrize("context, expected", [
    ({"app_state": "background", "error_category": "secure_store_access"}, {"app_state": "background", "error_category": "secure_store_access"}),
    ({"error_category": "notification_cancel"}, {"error_category": "notification_cancel"}),
    ({"app_state": "user-private-text", "error_category": "native-exception-with-private-text"}, {}),
    ({"app_state": ["active"], "error_category": {"private": "value"}}, {}),
])
def test_native_diagnostic_categories_are_closed_enums(client, context, expected):
    response = client.post(
        "/v1/client-events", data={"event": "console_error", "context": context}, format="json",
    )
    assert response.status_code == 202
    assert ClientEvent.objects.get().context == expected


@pytest.mark.django_db(transaction=True)
def test_event_commit_finishes_before_concurrent_account_purge(client):
    if connection.vendor != "postgresql":
        pytest.skip("Row-lock ordering needs PostgreSQL")
    from pubs.accounts import _hard_delete_locked, hard_delete
    from pubs.api.views import _update_usage_stats

    _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    event_inserted, allow_commit, purge_started, purge_locked = (Event() for _ in range(4))

    def paused_stats(events):
        event_inserted.set()
        assert allow_commit.wait(5)
        _update_usage_stats(events)

    def post_event():
        close_old_connections()
        try:
            http = APIClient()
            http.force_authenticate(user=account)
            return http.post("/v1/client-events", data={"event": "app_open"}, format="json").status_code
        finally:
            close_old_connections()

    def purge_account():
        close_old_connections()
        try:
            purge_started.set()
            hard_delete(account)
        finally:
            close_old_connections()

    def locked_purge(account):
        purge_locked.set()
        _hard_delete_locked(account)

    with patch("pubs.api.views._update_usage_stats", side_effect=paused_stats), patch("pubs.accounts._hard_delete_locked", side_effect=locked_purge), ThreadPoolExecutor(max_workers=2) as pool:
        pending_event = pool.submit(post_event)
        assert event_inserted.wait(5)
        pending_purge = pool.submit(purge_account)
        try:
            assert purge_started.wait(5)
            assert not purge_locked.wait(0.2), "purge passed the in-flight event's account lock"
        finally:
            allow_commit.set()
        assert pending_event.result(timeout=5) == 202
        pending_purge.result(timeout=5)
    assert not Account.objects.filter(pk=account.pk).exists()
    assert AccountUsageStats.objects.count() == 0
    assert ClientEvent.objects.count() == 0


@pytest.mark.django_db
def test_client_event_can_be_recorded_without_account(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "app_open",
            "severity": "info",
            "app_version": "v1.2.0 (42)",
            "platform": "ios",
            "os_version": "18.1",
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert event.account is None
    assert event.event == ClientEvent.Event.APP_OPEN
    assert AccountUsageStats.objects.count() == 0


@pytest.mark.django_db
def test_authenticated_client_events_update_usage_stats(client):
    token = _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)

    opened = client.post(
        "/v1/client-events",
        data={
            "event": "app_open",
            "severity": "info",
            "app_version": "v1.2.0 (42)",
            "platform": "ios",
            "os_version": "18.1",
        },
        format="json",
        **_auth(token),
    )
    distance = client.post(
        "/v1/client-events",
        data={
            "event": "walking_distance",
            "severity": "info",
            "context": {"distance_m": 375},
            "app_version": "v1.2.0 (42)",
            "platform": "ios",
        },
        format="json",
        **_auth(token),
    )
    failed_api = client.post(
        "/v1/client-events",
        data={
            "event": "api_failure",
            "severity": "warning",
            "context": {"operation": "pub_hours", "status": 503},
            "platform": "ios",
        },
        format="json",
        **_auth(token),
    )

    assert opened.status_code == status.HTTP_202_ACCEPTED
    assert distance.status_code == status.HTTP_202_ACCEPTED
    assert failed_api.status_code == status.HTTP_202_ACCEPTED

    stats_row = AccountUsageStats.objects.get(account=account)
    assert stats_row.app_open_count == 1
    assert stats_row.walked_distance_m == 375
    assert stats_row.api_failure_count == 1
    assert stats_row.client_warning_count == 1
    assert stats_row.last_app_version == "v1.2.0 (42)"
    assert stats_row.last_platform == "ios"


@pytest.mark.django_db
def test_a_batch_adds_up_in_one_write_and_keeps_the_last_known_device(client, django_assert_num_queries):
    _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)
    ios = {"app_version": "2.5.2", "platform": "ios", "os_version": "27.0"}
    batch = [
        {"event": "app_open", "app_version": "2.5.0", "platform": "ios", "os_version": "26.1"},
        {"event": "app_open", **ios},
        {"event": "walking_distance", "context": {"distance_m": 300}},
        {"event": "walking_distance", "context": {"distance_m": 75}},
        {"event": "not-an-event"},
        {"event": "app_foreground", "severity": "warning"},
        {"event": "api_failure", "severity": "error"},
    ]
    client.force_authenticate(user=account)
    with CaptureQueriesContext(connection) as single:
        client.post("/v1/client-events", data={"events": batch[:1]}, format="json")
    ClientEvent.objects.all().delete()
    AccountUsageStats.objects.all().delete()

    with django_assert_num_queries(len(single)):
        response = client.post("/v1/client-events", data={"events": batch}, format="json")

    assert response.status_code == 202
    events = list(ClientEvent.objects.order_by("id"))
    assert [event.event for event in events] == [
        "app_open", "app_open", "walking_distance", "walking_distance", "app_foreground", "api_failure",
    ]
    stats = AccountUsageStats.objects.get(account=account)
    assert (stats.app_open_count, stats.app_foreground_count, stats.walked_distance_m) == (2, 1, 375)
    assert (stats.api_failure_count, stats.client_warning_count, stats.client_error_count) == (1, 1, 1)
    assert (stats.last_app_version, stats.last_platform, stats.last_os_version) == ("2.5.2", "ios", "27.0")
    assert stats.last_app_open_at == events[1].created_at
    assert stats.last_event_at == events[-1].created_at


@pytest.mark.django_db
def test_client_event_payload_is_sanitized(client):
    token = _register(client)
    raw_uuid = "11111111-2222-4333-8444-555555555555"
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "console_error",
            "severity": "error",
            "message": f"Bearer super-secret-token user@example.com {raw_uuid}",
            "context": {
                "endpoint": "/v1/pub-hours?lat=50.1&lng=14.4",
                "distance_m": 999_999,
                "authorization": "Bearer should-not-store",
                "lat": 50.1,
                "error_message": "Failed for user@example.com",
            },
        },
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert "super-secret-token" not in event.message
    assert "user@example.com" not in event.message
    assert raw_uuid not in event.message
    assert event.message == "Bearer [redacted] [redacted-email] [redacted-uuid]"
    assert event.context == {
        "endpoint": "/v1/pub-hours",
        "distance_m": 50_000,
        "error_message": "Failed for [redacted-email]",
    }

    stats_row = AccountUsageStats.objects.get()
    assert stats_row.client_error_count == 1
    assert stats_row.walked_distance_m == 0


@pytest.mark.django_db
def test_client_event_redacts_party_join_code_from_message_and_endpoint(client):
    token = _register(client)
    response = client.post(
        "/v1/client-events",
        data={
            "event": "console_error",
            "message": "Failed /v1/party-evenings/PRAH24/games/stream join_code=PRAH24",
            "context": {
                "endpoint": "/v1/party-evenings/PRAH24/games?since=4",
                "error_message": "party_code=PRAH24",
            },
        },
        format="json",
        **_auth(token),
    )

    assert response.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    serialized = f"{event.message} {event.context}"
    assert "PRAH24" not in serialized
    assert "[redacted-party-code]" in serialized


@pytest.mark.django_db
def test_client_event_redacts_coordinates_from_message_and_stack(client):
    """Old clients that leak GPS into telemetry must not store coordinates."""

    token = _register(client)
    response = client.post(
        "/v1/client-events",
        data={
            "event": "unhandled_error",
            "message": "Geolocation error at lat=50.0875, lng: 14.4208",
            "context": {
                "stack": (
                    "at locate (50.0875111, 14.4208000)\n"
                    "at map (lat: -33.865143, longitude: 151.209900)"
                ),
                "error_message": "position 50.0875111,14.4208000 unavailable",
                # Useful non-sensitive diagnostics stay intact.
                "operation": "locate_pub",
                "status": 503,
            },
        },
        format="json",
        **_auth(token),
    )

    assert response.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    stored = json.dumps({"m": event.message, "c": event.context})
    for raw in (
        "50.0875",
        "14.4208",
        "50.0875111",
        "14.4208000",
        "-33.865143",
        "151.209900",
    ):
        assert raw not in stored
    assert "[redacted-coords]" in event.message
    assert "[redacted-coords]" in event.context["error_message"]
    assert event.context["operation"] == "locate_pub"
    assert event.context["status"] == 503


@pytest.mark.django_db
def test_counter_product_events_are_accepted_and_sanitized(client):
    token = _register(client)

    resp = client.post(
        "/v1/client-events",
        data={
            "event": "drink_sync_failed",
            "severity": "warning",
            "context": {
                "operation": "submit_drink",
                "status": 429,
                "sync_result": "retry",
                "retryable": True,
                "mode": "add",
                "delivery_state": "queued",
                "return_days": 2.4,
                "had_active_session": False,
                "pub_name": "U Zlatého tygra",
                "beer_name": "Plzeň",
                "lat": 50.0876,
                "lng": 14.4214,
            },
        },
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert event.event == ClientEvent.Event.DRINK_SYNC_FAILED
    assert event.context == {
        "operation": "submit_drink",
        "status": 429,
        "sync_result": "retry",
        "retryable": True,
        "mode": "add",
        "delivery_state": "queued",
        "return_days": 2,
        "had_active_session": False,
    }

    stats_row = AccountUsageStats.objects.get()
    assert stats_row.client_warning_count == 1


@pytest.mark.django_db
def test_drink_added_keeps_only_closed_enum_values(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "drink_added",
            "context": {
                "source": "hub",
                "had_active_session": True,
                "backdated": True,
                "drink_type": "shot",
                "place_context": "private",
            },
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().context == {
        "source": "hub",
        "had_active_session": True,
        "backdated": True,
        "drink_type": "shot",
        "place_context": "private",
    }


@pytest.mark.django_db
def test_drink_added_drops_free_text_on_the_drink_keys(client):
    """A beer name must not be storable by smuggling it into a typed key."""
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "drink_added",
            "context": {
                "source": "hub",
                "had_active_session": False,
                "drink_type": "Plzeňský Prazdroj 12°",
                "place_context": "U Zlatého tygra",
                "backdated": "yesterday",
            },
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().context == {
        "source": "hub",
        "had_active_session": False,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("event_name", ["counter_session_closed", "counter_session_resumed"])
def test_counter_session_lifecycle_events_are_accepted(client, event_name):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": event_name,
            "severity": "info",
            "context": {
                "reason": "manual",
                "pub_name": "U Zlatého tygra",
                "lat": 50.0876,
                "lng": 14.4214,
            },
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert event.event == event_name
    assert event.context == {"reason": "manual"}


@pytest.mark.django_db
def test_beer_form_scan_opened_event_is_accepted(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "beer_form_scan_opened",
            "severity": "info",
            "context": {"source": "counter_add_beer_form"},
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert event.event == ClientEvent.Event.BEER_FORM_SCAN_OPENED
    assert event.context == {"source": "counter_add_beer_form"}


@pytest.mark.django_db
def test_leaderboards_opened_event_is_accepted(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "leaderboards_opened",
            "severity": "info",
            "context": {"category": "beers", "period": "week"},
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert event.event == ClientEvent.Event.LEADERBOARDS_OPENED
    assert event.context == {}


@pytest.mark.django_db
def test_onboarding_event_is_accepted_with_slide_context(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "onboarding_started",
            "severity": "info",
            "context": {"slide": 2},
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert event.event == ClientEvent.Event.ONBOARDING_STARTED
    assert event.context == {"slide": 2}


@pytest.mark.django_db
def test_onboarding_auth_opened_event_is_accepted_with_slide_context(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "onboarding_auth_opened",
            "severity": "info",
            "context": {"slide": 2},
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert event.event == ClientEvent.Event.ONBOARDING_AUTH_OPENED
    assert event.context == {"slide": 2}


@pytest.mark.django_db
def test_screen_view_event_accepts_only_coarse_screen_names(client):
    token = _register(client)

    resp = client.post(
        "/v1/client-events",
        data={
            "event": "screen_viewed",
            "context": {
                "screen": "friend_profile",
                "previous_screen": "friends",
                "pathname": "/parta/private-account-id",
                "pub_name": "U Zlatého tygra",
            },
        },
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    event = ClientEvent.objects.get()
    assert event.context == {
        "screen": "friend_profile",
        "previous_screen": "friends",
    }


@pytest.mark.django_db
def test_screen_view_event_accepts_released_diary_screen_name(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "screen_viewed",
            "context": {"screen": "diary", "previous_screen": "beer"},
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().context == {
        "screen": "diary",
        "previous_screen": "beer",
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "screen",
    ["beer_rankings", "search", "stats", "receipt", "watched_beers", "plan_detail", "new_invite", "tour"],
)
def test_screen_view_event_accepts_new_look_screen_names(client, screen):
    resp = client.post(
        "/v1/client-events",
        data={"event": "screen_viewed", "context": {"screen": screen, "previous_screen": "friends"}},
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().context == {"screen": screen, "previous_screen": "friends"}


@pytest.mark.django_db
def test_screen_view_event_drops_unknown_screen_values(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "screen_viewed",
            "context": {
                "screen": "user@example.com",
                "previous_screen": "/parta/private-account-id",
            },
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().context == {}


@pytest.mark.django_db
def test_ui_interaction_accepts_only_allowlisted_target_and_action(client):
    token = _register(client)

    resp = client.post(
        "/v1/client-events",
        data={
            "event": "ui_interaction",
            "context": {
                "target": "community_join_request",
                "action": "submit",
                "label": "Přidat se k Pepovi",
                "account_id": "private-id",
            },
        },
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().context == {
        "target": "community_join_request",
        "action": "submit",
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("raw", "expected"),
    [(37, 37), ("12", 12), (0, 1), (5_000_000, 1_000)],
)
def test_ui_interaction_keeps_bounded_tap_count(client, raw, expected):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "ui_interaction",
            "context": {"target": "compass_skip", "action": "tap", "count": raw},
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().context == {
        "target": "compass_skip",
        "action": "tap",
        "count": expected,
    }


@pytest.mark.django_db
def test_ui_interaction_drops_unknown_target_and_action(client):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": "ui_interaction",
            "context": {
                "target": "profile_user@example.com",
                "action": "clicked_private-pub-id",
            },
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().context == {}


@pytest.mark.django_db
def test_account_export_includes_linked_telemetry(client):
    token = _register(client)
    client.post(
        "/v1/client-events",
        data={
            "event": "screen_viewed",
            "context": {"screen": "compass"},
            "app_version": "v2.0.0 (50)",
        },
        format="json",
        **_auth(token),
    )

    resp = client.get("/v1/account/export", **_auth(token))

    assert resp.status_code == status.HTTP_200_OK
    assert resp.json()["telemetry_events"] == [
        {
            "event": "screen_viewed",
            "severity": "info",
            "message": "",
            "context": {"screen": "compass"},
            "app_version": "v2.0.0 (50)",
            "platform": "",
            "os_version": "",
            "created_at": ClientEvent.objects.get().created_at.isoformat(),
        }
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "event_name",
    ["rating_synced", "rating_sync_failed", "visit_synced", "visit_sync_failed"],
)
def test_rating_and_visit_sync_events_are_accepted(client, event_name):
    resp = client.post(
        "/v1/client-events",
        data={
            "event": event_name,
            "severity": "warning" if event_name.endswith("_failed") else "info",
            "context": {"operation": "sync", "sync_result": "retry"},
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert ClientEvent.objects.get().event == event_name


@pytest.mark.django_db
def test_client_event_rejects_unknown_event(client):
    resp = client.post(
        "/v1/client-events",
        data={"event": "raw_payload_dump", "severity": "info"},
        format="json",
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert ClientEvent.objects.count() == 0


@pytest.mark.django_db
def test_request_logging_middleware_sets_request_id_header(client):
    resp = client.get("/v1/health", HTTP_X_REQUEST_ID="test-request-123")

    assert resp.status_code == status.HTTP_200_OK
    assert resp["X-Request-ID"] == "test-request-123"


@pytest.mark.django_db
def test_a_batch_records_every_valid_event_and_its_usage(client):
    token = _register(client)
    account = Account.objects.get(device_id=_DEVICE_ID)

    resp = client.post(
        "/v1/client-events",
        data={
            "events": [
                {"event": "app_open", "app_version": "v2.5.0 (1)", "platform": "ios"},
                {"event": "walking_distance", "context": {"distance_m": 120}, "platform": "ios"},
                {"event": "not_an_event", "platform": "ios"},
                {"event": "screen_viewed", "context": {"screen": "pub_page"}, "platform": "ios"},
            ]
        },
        format="json",
        **_auth(token),
    )

    assert resp.status_code == status.HTTP_202_ACCEPTED
    assert sorted(ClientEvent.objects.values_list("event", flat=True)) == [
        "app_open",
        "screen_viewed",
        "walking_distance",
    ]
    stats_row = AccountUsageStats.objects.get(account=account)
    assert stats_row.app_open_count == 1
    assert stats_row.walked_distance_m == 120


@pytest.mark.django_db
def test_every_event_of_a_batch_counts_toward_the_rate_limit(client, monkeypatch):
    from rest_framework.throttling import ScopedRateThrottle

    rates = dict(ScopedRateThrottle.THROTTLE_RATES)
    rates["client_events"] = "3/min"
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", rates)
    token = _register(client)

    def send(count):
        events = [{"event": "app_open", "platform": "ios"}] * count
        data = {"events": events} if count > 1 else events[0]
        return client.post("/v1/client-events", data=data, format="json", **_auth(token)).status_code

    assert [send(2), send(2), send(1), send(1)] == [
        status.HTTP_202_ACCEPTED,
        status.HTTP_429_TOO_MANY_REQUESTS,
        status.HTTP_202_ACCEPTED,
        status.HTTP_429_TOO_MANY_REQUESTS,
    ]
    assert ClientEvent.objects.count() == 3


@pytest.mark.django_db
def test_a_body_that_is_not_json_still_counts_toward_the_rate_limit(client, monkeypatch):
    from rest_framework.throttling import ScopedRateThrottle

    rates = dict(ScopedRateThrottle.THROTTLE_RATES)
    rates["client_events"] = "1/min"
    monkeypatch.setattr(ScopedRateThrottle, "THROTTLE_RATES", rates)

    statuses = [
        client.post("/v1/client-events", data="{", content_type="application/json").status_code
        for _ in range(2)
    ]

    assert statuses == [status.HTTP_400_BAD_REQUEST, status.HTTP_429_TOO_MANY_REQUESTS]


@pytest.mark.django_db
@pytest.mark.parametrize("events", [[], "app_open", [{"event": "app_open"}] * 26])
def test_a_batch_outside_the_limits_is_refused(client, events):
    resp = client.post("/v1/client-events", data={"events": events}, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert ClientEvent.objects.count() == 0
