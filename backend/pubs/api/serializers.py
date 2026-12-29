"""
pubs.api.serializers — request/response serializers for the pub-hours API.

Request body (POST /v1/pub-hours):
    {
        "pubs": [{"name": str, "lat": float, "lng": float, "city"?: str}],
        "sync_budget"?: int  -- max pubs to enrich synchronously; 0 = queue-only
                               -- (default SYNC_ENRICH_BUDGET)
    }

Response body:
    {
        "results": [
            {
                "key": str,         -- geohash-8 cache key
                "name": str,
                "opening_hours": str|null,
                "isOpenNow": bool|null,
                "nextChange": str|null,  -- ISO-8601 datetime WITH Europe/Prague offset
                                         --   (e.g. 2026-06-08T23:00:00+02:00), NOT UTC.
                                         --   The mobile chip reads the literal HH:MM as
                                         --   Prague wall-clock, so do not normalise to UTC.
                "status": "ok|unknown|pending|error",
                "source": str|null,
                "confidence": float|null,
                "rating": float|null,       -- source star rating, 0-5
                "ratingCount": int|null,    -- number of source ratings
                "ratingLabel": str|null,    -- source label, e.g. "Velmi dobré"
                "hasGarden": bool|null,     -- source says there is a garden/outdoor seating
                "venueKind": "pub|maybe|not_pub|unknown"  -- draft-beer classification
            }
        ]
    }
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import EmailValidator
from django.db.models import Q
from django.utils import timezone as dj_timezone
from django.utils.translation import gettext
from rest_framework import serializers

from pubs import accounts
from pubs.accounts import AccountError
from pubs.beer_catalog import (
    BEER_PRICE_MAX_CZK,
    BEER_PRICE_MIN_CZK,
    BEER_VOLUME_MAX_ML,
    BEER_VOLUME_MIN_ML,
    normalize_beer_payload,
    normalize_beer_text,
)
from pubs.i18n import current_locale, normalize_locale
from pubs.mapper import maper_levels, maper_progress, maper_xp_rules
from pubs.models import (
    BEER_CHECKIN_MAX_TAGS,
    BEER_CHECKIN_TAGS,
    PUB_RATING_MAX_TAGS,
    PUB_RATING_TAGS,
    Account,
    BeerCheckIn,
    BeerCheckInReaction,
    BeerPhoto,
    ClientEvent,
    ContentReport,
    DrinkLog,
    EmailCredential,
    FeedbackReport,
    FriendActivityReaction,
    FriendActivityResponse,
    FriendBlock,
    FriendInviteCode,
    FriendNotification,
    FriendPubActivity,
    Friendship,
    PartyGame,
    PhotoContest,
    PhotoContestEntry,
    PubAmenityVote,
    PublishedNight,
    PublishedNightComment,
    PubNameCorrection,
    PubRating,
    PubReport,
    PushDevice,
    ReleaseNote,
    UserAddedPub,
)
from pubs.pivar import pivar_levels, pivar_progress, pivar_xp_rules
from pubs.privacy import redact_party_codes

from .profile_helpers import (
    derive_account_achievements,
    derive_account_badge_progress,
    derive_account_profile_stats,
)
from .ugc_consent import ugc_consent_snapshot

# ---------------------------------------------------------------------------
# Request serializers


def normalize_pub_rating_tags(value: object) -> list[str]:
    """Known pub tags in the order given, each once, at most PUB_RATING_MAX_TAGS."""

    if not isinstance(value, list):
        return []
    tags = list(dict.fromkeys(tag for tag in value if isinstance(tag, str) and tag in PUB_RATING_TAGS))
    return tags[:PUB_RATING_MAX_TAGS]


def normalize_beer_checkin_tags(value: object) -> list[str]:
    if value is None or not isinstance(value, list):
        return []
    allowed = set(BEER_CHECKIN_TAGS)
    tags = []
    seen = set()
    for tag in value:
        if not isinstance(tag, str) or tag not in allowed or tag in seen:
            continue
        tags.append(tag)
        seen.add(tag)
        if len(tags) >= BEER_CHECKIN_MAX_TAGS:
            break
    return tags


# ---------------------------------------------------------------------------

EXPO_PUSH_TOKEN_RE = re.compile(r"^(?:Expo|Exponent)PushToken\[[A-Za-z0-9_-]+\]$")


class _LatLngBoundsValidationMixin:
    """Shared lat/lng range validators for the geo request/query serializers.

    Mixed in (not subclassed from Serializer) so it carries no fields of its own;
    DRF still discovers ``validate_lat`` / ``validate_lng`` via the MRO. Keeps the
    bounds + error messages identical across every endpoint that accepts a point.
    """

    def validate_lat(self, value: float) -> float:
        if not (-90.0 <= value <= 90.0):
            raise serializers.ValidationError("Latitude must be between -90 and 90.")
        return value

    def validate_lng(self, value: float) -> float:
        if not (-180.0 <= value <= 180.0):
            raise serializers.ValidationError("Longitude must be between -180 and 180.")
        return value


class _Pub200NameValidationMixin:
    """Shared 'name' validator: strip, reject empty, cap at 200 chars.

    Tightens PubInputSerializer's 255-char field to the 1..200 wire contract used
    by the user-added pub / drink / friend-activity write endpoints.
    """

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Pub name must not be empty.")
        if len(value) > 200:
            raise serializers.ValidationError("Pub name must be at most 200 characters.")
        return value


class PubInputSerializer(_LatLngBoundsValidationMixin, serializers.Serializer):
    """A single pub entry in the request body."""

    name = serializers.CharField(max_length=255)
    lat = serializers.FloatField()
    lng = serializers.FloatField()
    city = serializers.CharField(max_length=128, required=False, allow_null=True, allow_blank=True)


class PubHoursRequestSerializer(serializers.Serializer):
    """Top-level request body for POST /v1/pub-hours."""

    pubs = PubInputSerializer(many=True, min_length=1)
    # Hard upper bound on synchronous (in-request) fetches a client may request.
    # Each sync fetch is throttled (~FIRMY_MIN_INTERVAL_SEC), so an unbounded
    # value would let a single request tie the worker up for minutes. The value
    # is further clamped server-side to settings.SYNC_ENRICH_BUDGET in
    # get_or_enrich; this max_value is the request-level ceiling.
    sync_budget = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=5
    )

    def validate_pubs(self, value: list) -> list:
        if len(value) > 50:
            raise serializers.ValidationError("At most 50 pubs may be queried at once.")
        return value


class PubReportRequestSerializer(PubInputSerializer):
    """Request body for POST /v1/pub-reports."""

    reason = serializers.ChoiceField(choices=PubReport.Reason.choices)
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )
    address = serializers.CharField(
        max_length=255,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )


class PubNameCorrectionRequestSerializer(PubInputSerializer):
    """Request body for POST /v1/pub-name-corrections."""

    client_id = serializers.UUIDField()
    suggested_name = serializers.CharField(max_length=200, trim_whitespace=True)
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )
    address = serializers.CharField(
        max_length=255,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )

    def validate_suggested_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Suggested pub name must not be empty.")
        if len(value) > 200:
            raise serializers.ValidationError("Suggested pub name must be at most 200 characters.")
        return value


class UserAddedPubRequestSerializer(_Pub200NameValidationMixin, PubInputSerializer):
    """Request body for POST /v1/pubs.

    Lets a user add a pub missing from the nearby search results. Coordinates
    are still bounds-checked by PubInputSerializer; the fields below are the
    retry idempotency key and human location hints. New clients may omit
    coordinates when they provide a complete address and city; released clients
    may continue submitting their already-resolved coordinates.
    """

    lat = serializers.FloatField(required=False)
    lng = serializers.FloatField(required=False)
    client_id = serializers.UUIDField()
    location_source = serializers.CharField(
        max_length=32,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
    )
    address = serializers.CharField(
        max_length=255,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )

    def validate(self, attrs: dict) -> dict:
        has_lat = "lat" in attrs
        has_lng = "lng" in attrs
        if has_lat != has_lng:
            raise serializers.ValidationError("lat and lng must be provided together.")

        has_complete_address = bool(attrs.get("address") and attrs.get("city"))
        if not has_complete_address and not (has_lat and has_lng):
            raise serializers.ValidationError(
                "Provide both address and city, or legacy lat and lng coordinates."
            )
        return attrs


class UserAddedPubRenameRequestSerializer(_Pub200NameValidationMixin, serializers.Serializer):
    """Additive owner edit contract for PATCH /v1/pubs/<client_id>.

    Released clients only send ``name``. New clients may also correct the full
    location tuple; keeping it atomic prevents an offline retry from briefly
    pairing a new address with stale coordinates (or vice versa).
    """

    name = serializers.CharField(max_length=255, required=False)
    address = serializers.CharField(max_length=255, required=False, trim_whitespace=True)
    city = serializers.CharField(max_length=128, required=False, trim_whitespace=True)
    lat = serializers.FloatField(required=False, min_value=-90, max_value=90)
    lng = serializers.FloatField(required=False, min_value=-180, max_value=180)

    def validate(self, attrs: dict) -> dict:
        if not attrs:
            raise serializers.ValidationError("Provide a name or a complete location correction.")

        location_fields = {"address", "city", "lat", "lng"}
        supplied_location_fields = location_fields.intersection(attrs)
        if supplied_location_fields and supplied_location_fields != location_fields:
            raise serializers.ValidationError(
                "Address, city, lat and lng must be provided together."
            )
        if supplied_location_fields and (not attrs["address"] or not attrs["city"]):
            raise serializers.ValidationError("Address and city must not be empty.")
        return attrs


class FeedbackRequestSerializer(serializers.Serializer):
    """Request body for POST /v1/feedback."""

    client_id = serializers.UUIDField()
    category = serializers.ChoiceField(choices=FeedbackReport.Category.choices)
    message = serializers.CharField(max_length=4000, trim_whitespace=True)
    contact_type = serializers.ChoiceField(
        choices=FeedbackReport.ContactType.choices,
        required=False,
        allow_blank=True,
        default="",
    )
    contact = serializers.CharField(
        max_length=254, required=False, allow_blank=True, default="", trim_whitespace=True
    )
    app_version = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default="", trim_whitespace=True
    )
    platform = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default="", trim_whitespace=True
    )
    os_version = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default="", trim_whitespace=True
    )

    def validate_message(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("Message must not be empty.")
        return value

    def validate(self, attrs: dict) -> dict:
        contact = (attrs.get("contact") or "").strip()
        contact_type = attrs.get("contact_type") or ""

        if not contact:
            # No contact given — normalise both fields to empty.
            attrs["contact"] = ""
            attrs["contact_type"] = ""
            return attrs

        if contact_type == FeedbackReport.ContactType.EMAIL:
            try:
                EmailValidator()(contact)
            except DjangoValidationError as exc:
                raise serializers.ValidationError(
                    {"contact": "Enter a valid e-mail address."}
                ) from exc
        elif contact_type == FeedbackReport.ContactType.INSTAGRAM:
            # Store the bare handle without a single leading "@".
            contact = contact.removeprefix("@")
        else:
            raise serializers.ValidationError(
                {"contact_type": "contact_type is required when contact is given."}
            )

        attrs["contact"] = contact
        attrs["contact_type"] = contact_type
        return attrs


class ContentReportRequestSerializer(serializers.Serializer):
    """Request body for POST /v1/content-reports."""

    target_account_id = serializers.UUIDField()
    reason = serializers.ChoiceField(choices=ContentReport.Reason.choices)
    comment = serializers.CharField(
        max_length=1000,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    # Additive (photo diary): report a specific beer photo. When present the
    # view verifies the reporter can actually SEE that photo and snapshots its
    # URL + caption for moderation.
    photo_id = serializers.UUIDField(required=False, allow_null=True)
    # Additive (Výčep): pin a report to one explicitly published night. The
    # view verifies both ownership and visibility before snapshotting it.
    night_id = serializers.UUIDField(required=False, allow_null=True)
    # Additive (moderation): pin a report to one specific night comment. The
    # view re-checks the full comment-list visibility contract and snapshots
    # the comment body with its author for moderation.
    comment_id = serializers.UUIDField(required=False, allow_null=True)
    # Additive (Piva tab): report one beer review (a check-in the reporter can see).
    checkin_id = serializers.UUIDField(required=False, allow_null=True)
    # Additive (Domluva): report one message of a ping or plan the reporter can see.
    message_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs: dict) -> dict:
        targets = [
            key
            for key in ("photo_id", "night_id", "comment_id", "checkin_id", "message_id")
            if attrs.get(key) is not None
        ]
        if len(targets) > 1:
            raise serializers.ValidationError(
                "Report only one target: photo, night, comment, review or message."
            )
        return attrs


class RestorePurchasesRequestSerializer(serializers.Serializer):
    """Receipt identifiers captured now; provider verification can be added later."""

    platform = serializers.ChoiceField(choices=["apple", "google"])
    product_id = serializers.CharField(
        max_length=128, required=False, allow_blank=True, default="", trim_whitespace=True
    )
    original_transaction_id = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default="", trim_whitespace=True
    )
    transaction_id = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default="", trim_whitespace=True
    )
    expires_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate(self, attrs: dict) -> dict:
        if not (attrs.get("original_transaction_id") or attrs.get("transaction_id")):
            raise serializers.ValidationError(
                {"transaction_id": "A transaction identifier is required."}
            )
        return attrs


class AccountDeletionOperationSerializer(serializers.Serializer):
    """Validate the client-generated capability used to recover a lost 204.

    Only RFC-4122 UUIDv4 values are accepted: unlike sequential/time-based UUIDs,
    a v4 UUID carries enough unpredictable entropy to be safe as the sole key on
    the unauthenticated completion-status endpoint.
    """

    operation_id = serializers.UUIDField()

    def validate_operation_id(self, value: uuid.UUID) -> uuid.UUID:
        if value.version != 4 or value.variant != uuid.RFC_4122:
            raise serializers.ValidationError("operation_id must be an RFC-4122 UUIDv4.")
        return value


class UGCConsentRequestSerializer(serializers.Serializer):
    """Request body for PUT /v1/account/me/ugc-consent."""

    version = serializers.CharField(max_length=32)


# ---------------------------------------------------------------------------
# Client observability (POST /v1/client-events)
# ---------------------------------------------------------------------------

_MAX_CLIENT_EVENT_CONTEXT_KEYS = 16
_MAX_CLIENT_EVENT_DISTANCE_M = 50_000
_MAX_CLIENT_EVENT_SLIDE = 100
# Taps folded into one aggregated ui_interaction event (skip/reroll bursts).
_MAX_CLIENT_EVENT_COUNT = 1_000
_CLIENT_EVENT_SCREEN_NAMES = {
    "compass",
    "beer",
    "diary",
    "friends",
    "profile",
    "onboarding",
    "settings",
    "home_point",
    "celebration",
    "about",
    "privacy",
    "report",
    "contribute",
    "add_pub",
    "suggest_pub_event",
    "evening_detail",
    "beer_detail",
    "taproom",
    "sign_in",
    "password_reset",
    "email_verification",
    "account",
    "profile_privacy",
    "profile_edit",
    "party_settings",
    "badges",
    "leaderboards",
    "invite",
    "friend_profile",
    "photo_detail",
    "photo_contest",
    "community_events",
    "my_added_pubs",
    "profile_photos",
    "pub_page",
    # New-look screens without an older equivalent.
    "beer_rankings",
    "search",
    "stats",
    "receipt",
    "watched_beers",
    "plan_detail",
    "new_invite",
    "tour",
    "party_leaderboard",
}
# Mirror of UI_INTERACTION_TARGETS in src/data/uxTelemetry.ts. A target missing
# here is silently dropped, which is how a week of 3.0 taps landed as an unknown
# target; src/data/__tests__/uxTelemetry.test.ts fails when the two drift apart.
_CLIENT_EVENT_INTERACTION_TARGETS = {
    "tab_compass",
    "tab_beer",
    "tab_friends",
    "tab_profile",
    "tab_community",
    "compass_mode_nearest",
    "compass_mode_surprise",
    "compass_map_open",
    "compass_return",
    "compass_filters_open",
    "compass_filters_apply",
    "compass_filters_clear",
    "compass_more_open",
    "compass_settings_open",
    "compass_add_pub_open",
    "compass_pub_card_open",
    "compass_pub_reveal",
    "compass_directions_open",
    "compass_reroll",
    "compass_skip",
    "compass_focus_clear",
    "compass_report_open",
    "compass_rename_open",
    "map_pub_select",
    "map_live_select",
    "map_layer_all",
    "map_layer_visited",
    "map_layer_friends",
    "map_locate",
    "map_more_open",
    "map_pub_detail_open",
    "map_list_open",
    "map_aim_compass",
    "map_add_pub_open",
    "beer_counter_segment",
    "beer_diary_segment",
    "beer_counter_more",
    "beer_stats_open",
    "counter_place_open",
    "counter_add_drink_open",
    "counter_repeat_drink",
    "counter_drink_form_submit",
    "counter_menu_scan_open",
    "counter_finish_open",
    "counter_resume",
    "counter_share_friends",
    "diary_evening_open",
    "diary_beer_open",
    "diary_historical_open",
    "diary_retry",
    "profile_edit_open",
    "profile_diary_open",
    "profile_more_open",
    "profile_badges_open",
    "profile_code_open",
    "profile_signup_open",
    "profile_photos_open",
    "profile_settings_open",
    "profile_leaderboards_open",
    "profile_friends_manage_open",
    "settings_more_open",
    "settings_privacy_open",
    "settings_distance_change",
    "settings_hide_closed",
    "settings_prefer_rated",
    "settings_hide_names",
    "settings_pub_reminders",
    "settings_beer_reminders",
    "settings_haptics",
    "settings_sound",
    "settings_water_nudge",
    "settings_marketing_emails",
    "settings_account_open",
    "settings_navigation_google",
    "settings_navigation_mapy",
    "onboarding_next",
    "onboarding_skip",
    "onboarding_auth_open",
    "auth_login_mode",
    "auth_register_mode",
    "auth_email_submit",
    "auth_apple_submit",
    "auth_google_submit",
    "auth_reset_open",
    "auth_reset_submit",
    "add_pub_location",
    "add_pub_submit",
    "add_pub_cancel",
    "friends_more_open",
    "friends_manage_open",
    "friends_profile_open",
    "friends_request_accept",
    "friends_request_decline",
    "friends_push_enable",
    "friends_end_broadcast",
    "friends_load_more",
    "friends_taproom_open",
    "friends_leaderboards_open",
    "friends_photo_contest_open",
    "community_nearby_tab",
    "community_mine_tab",
    "community_create_tab",
    "community_locate",
    "community_publish",
    "community_join_request",
    "community_leave",
    "community_cancel_request",
    "community_request_accept",
    "community_request_decline",
    "community_cancel_event",
    "community_report",
    "friend_follow",
    "friend_invite_share",
    "friend_invite_copy",
    "friend_request_send",
    "parta_activity_share",
    "parta_reaction_add",
    "photo_contest_enter",
    "photo_contest_vote",
    "counter_contest_nudge_open",
    "counter_contest_nudge_dismiss",
    "first_beer_prompt",
    "night_publish",
    "night_unpublish",
    "night_react",
    "night_invite_open",
    "night_games_open",
    "night_join_code_open",
    "night_last_open",
}
_CLIENT_EVENT_INTERACTION_ACTIONS = {
    "tap",
    "select",
    "toggle_on",
    "toggle_off",
    "submit",
    "success",
    "failure",
    "cancel",
    "retry",
    "share",
    "accept",
    "decline",
    "load_more",
    "shown",
}
# Values, not just key names. `drink_type` and `place_context` mirror
# DrinkLog's choices; anything else is dropped rather than stored, so a beer
# name can never ride in on a key that only checked its own spelling.
_CLIENT_EVENT_DRINK_TYPES = {choice.value for choice in DrinkLog.DrinkType}
_CLIENT_EVENT_PLACE_CONTEXTS = {choice.value for choice in DrinkLog.PlaceContext}
_CLIENT_EVENT_NATIVE_ENUMS = {
    "app_state": {"active", "inactive", "background", "unknown"},
    "error_category": {
        "secure_store_read", "secure_store_access", "geofence_task",
        "notification_schedule", "notification_cancel", "permission", "unknown",
    },
}
_CLIENT_EVENT_CONTEXT_KEYS = {
    "operation",
    "endpoint",
    "status",
    "reason",
    "error_name",
    "error_message",
    "stack",
    "source",
    "mode",
    "queue",
    "pending_count",
    "sync_result",
    "delivery_state",
    "return_days",
    "had_active_session",
    "backdated",
    "drink_type",
    "place_context",
    "retryable",
    "distance_m",
    "duration_ms",
    "slide",
    "screen",
    "previous_screen",
    "target",
    "action",
    "count",
    *_CLIENT_EVENT_NATIVE_ENUMS,
}
_EMAIL_RE = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w.-]+\.[A-Za-z]{2,}")
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_LONG_TOKEN_RE = re.compile(r"\b[A-Za-z0-9._~+/=-]{32,}\b")
# GPS coordinates from any client generation: labeled lat/lng values
# ("lat=50.08", "longitude: 14.42") and bare high-precision pairs. Three
# decimals already resolve to ~100 m, so finer values never get stored.
_LABELED_COORD_RE = re.compile(
    r"\b[\"']?(?:lat|lng|lon|latitude|longitude)[\"']?\s*[:=]\s*-?\d{1,3}(?:\.\d+)?",
    re.IGNORECASE,
)
_COORD_PAIR_RE = re.compile(r"-?\d{1,3}\.\d{3,}\s*,\s*-?\d{1,3}\.\d{3,}")


def _sanitize_client_text(value: object, *, max_len: int) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = _COORD_PAIR_RE.sub("[redacted-coords]", text)
    text = _LABELED_COORD_RE.sub("[redacted-coords]", text)
    text = _BEARER_RE.sub("Bearer [redacted]", text)
    text = _EMAIL_RE.sub("[redacted-email]", text)
    text = _UUID_RE.sub("[redacted-uuid]", text)
    text = _LONG_TOKEN_RE.sub("[redacted-token]", text)
    text = redact_party_codes(text)
    return text[:max_len]


def _sanitize_client_scalar(key: str, value: object) -> object | None:
    if value is None:
        return None

    if key in _CLIENT_EVENT_NATIVE_ENUMS:
        return value if isinstance(value, str) and value in _CLIENT_EVENT_NATIVE_ENUMS[key] else None

    if key in {"screen", "previous_screen"}:
        screen = str(value).strip()
        return screen if screen in _CLIENT_EVENT_SCREEN_NAMES else None

    if key == "target":
        target = str(value).strip()
        return target if target in _CLIENT_EVENT_INTERACTION_TARGETS else None

    if key == "action":
        action = str(value).strip()
        return action if action in _CLIENT_EVENT_INTERACTION_ACTIONS else None

    if key == "drink_type":
        drink_type = str(value).strip()
        return drink_type if drink_type in _CLIENT_EVENT_DRINK_TYPES else None

    if key == "place_context":
        place_context = str(value).strip()
        return place_context if place_context in _CLIENT_EVENT_PLACE_CONTEXTS else None

    if key == "backdated":
        return value if isinstance(value, bool) else None

    if key == "endpoint":
        return _sanitize_client_text(value, max_len=240).split("?", 1)[0]

    if key == "distance_m":
        try:
            distance = int(value)
        except (TypeError, ValueError):
            return None
        return max(0, min(distance, _MAX_CLIENT_EVENT_DISTANCE_M))

    if key == "slide":
        try:
            slide = int(value)
        except (TypeError, ValueError):
            return None
        return max(0, min(slide, _MAX_CLIENT_EVENT_SLIDE))

    if key == "count":
        try:
            count = int(value)
        except (TypeError, ValueError):
            return None
        return max(1, min(count, _MAX_CLIENT_EVENT_COUNT))

    if key in {"status", "pending_count", "return_days", "duration_ms"}:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    if isinstance(value, bool):
        return value

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value

    max_len = 800 if key == "stack" else 240
    return _sanitize_client_text(value, max_len=max_len)


class ClientEventRequestSerializer(serializers.Serializer):
    """Sanitized client telemetry event.

    The backend intentionally stores only a strict event/context whitelist. This
    keeps telemetry useful for aggregate diagnostics while avoiding bearer
    tokens, coordinates, free-form request payloads and user-entered content.
    """

    event = serializers.ChoiceField(choices=ClientEvent.Event.choices)
    severity = serializers.ChoiceField(
        choices=ClientEvent.Severity.choices,
        required=False,
        default=ClientEvent.Severity.INFO,
    )
    message = serializers.CharField(
        max_length=300,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    context = serializers.JSONField(required=False, default=dict)
    app_version = serializers.CharField(
        max_length=64,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    platform = serializers.CharField(
        max_length=32,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    os_version = serializers.CharField(
        max_length=64,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )

    def validate_message(self, value: str) -> str:
        return _sanitize_client_text(value, max_len=300)

    def validate_context(self, value: object) -> dict:
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError("context must be an object.")

        sanitized: dict[str, object] = {}
        for raw_key, raw_value in value.items():
            key = str(raw_key)
            if key not in _CLIENT_EVENT_CONTEXT_KEYS:
                continue
            clean_value = _sanitize_client_scalar(key, raw_value)
            if clean_value is None:
                continue
            sanitized[key] = clean_value
            if len(sanitized) >= _MAX_CLIENT_EVENT_CONTEXT_KEYS:
                break
        return sanitized


class PushDeviceRequestSerializer(serializers.Serializer):
    """Request body for PUT /v1/push-device."""

    client_revision = serializers.IntegerField(
        required=False, min_value=1, max_value=9007199254740991
    )
    push_token = serializers.CharField(max_length=512, trim_whitespace=True)
    platform = serializers.ChoiceField(
        choices=PushDevice.Platform.choices,
        required=False,
        default=PushDevice.Platform.UNKNOWN,
    )
    permission_status = serializers.ChoiceField(
        choices=PushDevice.PermissionStatus.choices,
        required=False,
        default=PushDevice.PermissionStatus.GRANTED,
    )
    enabled = serializers.BooleanField(required=False, default=True)
    app_version = serializers.CharField(
        max_length=64,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    # Additive: released app versions never send this. Anything unrecognised is
    # normalized to "cs" instead of rejected, so a newer client can never brick
    # its offline queue on a language tag.
    locale = serializers.CharField(
        # Generous bound so a full BCP-47 tag ("en-US-POSIX") normalizes instead
        # of 400ing; validate_locale collapses it to "cs" or "en" anyway.
        max_length=64,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    # Additive: Parta pushes on this device. Absent leaves the stored value alone.
    friend_push = serializers.BooleanField(required=False)

    def validate_push_token(self, value: str) -> str:
        if not value:
            raise serializers.ValidationError("push_token must not be empty.")
        if EXPO_PUSH_TOKEN_RE.fullmatch(value) is None:
            raise serializers.ValidationError("push_token must be a valid Expo push token.")
        return value

    def validate_locale(self, value: str) -> str:
        return normalize_locale(value) if value else ""


class PushDeviceDeleteSerializer(serializers.Serializer):
    """Request body for DELETE /v1/push-device."""

    client_revision = serializers.IntegerField(
        required=False, min_value=1, max_value=9007199254740991
    )
    push_token = serializers.CharField(max_length=512, trim_whitespace=True)

    def validate_push_token(self, value: str) -> str:
        if not value:
            raise serializers.ValidationError("push_token must not be empty.")
        if EXPO_PUSH_TOKEN_RE.fullmatch(value) is None:
            raise serializers.ValidationError("push_token must be a valid Expo push token.")
        return value


class PushDeviceResponseSerializer(serializers.ModelSerializer):
    """Response body for a push-device registration. The token is intentionally omitted."""

    class Meta:
        model = PushDevice
        fields = [
            "id",
            "platform",
            "permission_status",
            "enabled",
            "app_version",
            "locale",
            "created_at",
            "updated_at",
            "last_registered_at",
        ]
        read_only_fields = fields


class FriendProfileSerializer(serializers.ModelSerializer):
    """Compact public profile shape used by the friend endpoints."""

    id = serializers.UUIDField(source="public_id", read_only=True)
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = Account
        fields = [
            "id",
            "nickname",
            "display_name",
            "avatar_url",
            "is_public",
        ]
        read_only_fields = fields

    def get_avatar_url(self, obj: Account) -> str | None:
        if not obj.avatar:
            return None
        try:
            url = obj.avatar.url
        except (ValueError, AttributeError):
            return None
        request = self.context.get("request")
        if request is not None:
            url = request.build_absolute_uri(url)
        last_seen = getattr(obj, "last_seen_at", None)
        if last_seen is not None:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}v={int(last_seen.timestamp())}"
        return url


class FriendSearchQuerySerializer(serializers.Serializer):
    """Query params for GET /v1/friends/search."""

    q = serializers.CharField(
        max_length=40,
        trim_whitespace=True,
        required=False,
        allow_blank=True,
        default="",
    )
    suggest = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs: dict) -> dict:
        query = attrs.get("q", "").strip().removeprefix("@")
        if not attrs.get("suggest") and len(query) < 2:
            raise serializers.ValidationError(
                {"q": "q must contain at least 2 characters."}
            )
        attrs["q"] = query
        return attrs


class LeaderboardQuerySerializer(serializers.Serializer):
    """Query params for GET /v1/leaderboards."""

    VALID_CATEGORIES = {"beers", "pubs", "mapper"}
    VALID_PERIODS = {"week", "month", "year", "all"}

    category = serializers.CharField(required=False, default="beers")
    period = serializers.CharField(required=False, default="week")
    limit = serializers.IntegerField(required=False, default=50, min_value=1, max_value=50)
    cursor = serializers.IntegerField(required=False, min_value=1)

    def validate_category(self, value: str) -> str:
        value = value.strip().lower()
        if value not in self.VALID_CATEGORIES:
            raise serializers.ValidationError("category must be beers, pubs or mapper.")
        return value

    def validate_period(self, value: str) -> str:
        value = value.strip().lower()
        if value not in self.VALID_PERIODS:
            raise serializers.ValidationError("period must be week, month, year or all.")
        return value

    def validate(self, attrs: dict) -> dict:
        if attrs["category"] == "mapper":
            attrs["period"] = "all"
        return attrs


class FriendRequestCreateSerializer(serializers.Serializer):
    """Request body for POST /v1/friends/requests.

    Since Parta 3.0 a request may also be initiated from an opaque
    ``invite_code`` (the QR / deep-link growth loop). Exactly one of the three
    alternatives must be supplied; the existing id / nickname paths are unchanged.
    """

    target_account_id = serializers.UUIDField(required=False)
    nickname = serializers.CharField(
        max_length=20,
        required=False,
        allow_blank=False,
        trim_whitespace=True,
    )
    invite_code = serializers.CharField(
        max_length=32,
        required=False,
        allow_blank=False,
        trim_whitespace=True,
    )

    def validate(self, attrs: dict) -> dict:
        provided = sum(
            1
            for key in ("target_account_id", "nickname", "invite_code")
            if attrs.get(key)
        )
        if provided != 1:
            raise serializers.ValidationError(
                "Send exactly one of target_account_id, nickname or invite_code."
            )
        return attrs


class FriendActivityRequestSerializer(_Pub200NameValidationMixin, PubInputSerializer):
    """Request body for POST /v1/friends/pub-activity."""

    client_id = serializers.UUIDField()
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )
    message = serializers.CharField(
        max_length=160,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    started_at = serializers.DateTimeField(required=False, allow_null=True)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)
    # NEW (Parta 3.0): a future time turns this into a `plan` row that a worker
    # converts to a live broadcast at that time. Absent / in the past → live now.
    scheduled_for = serializers.DateTimeField(required=False, allow_null=True)
    # Optional explicit audience. Absent/null preserves legacy "all accepted
    # friends"; present list is intersected with accepted, non-blocked friends.
    recipient_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        allow_empty=False,
    )
    # Sent from a Tour de pub run: only picks the push wording, no new column.
    tour_title = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    # True while the crew is still walking to the stop rather than sitting in it.
    tour_heading = serializers.BooleanField(required=False, default=False)
    # Cinknutí to one friend from their profile: join my live ping at the same pub instead of
    # replacing its audience, and tell only the friends who were not in it yet.
    add_recipients = serializers.BooleanField(required=False, default=False)


class FriendshipSerializer(serializers.ModelSerializer):
    """Friend request row with both endpoints embedded."""

    id = serializers.UUIDField(source="public_id", read_only=True)
    requester = FriendProfileSerializer(read_only=True)
    recipient = FriendProfileSerializer(read_only=True)

    class Meta:
        model = Friendship
        fields = [
            "id",
            "status",
            "requester",
            "recipient",
            "requested_at",
            "responded_at",
            "updated_at",
        ]
        read_only_fields = fields


class FriendActivityResponseSerializer(serializers.Serializer):
    """Request body for POST /v1/friends/pub-activity/<id>/respond (input only)."""

    response = serializers.ChoiceField(choices=FriendActivityResponse.Response.choices)
    # An answer can carry a message for the Domluva; released apps send neither field.
    message = serializers.CharField(
        max_length=300, required=False, allow_blank=True, default="", trim_whitespace=True
    )
    message_client_id = serializers.UUIDField(required=False)

    def validate(self, attrs: dict) -> dict:
        if attrs.get("message") and not attrs.get("message_client_id"):
            raise serializers.ValidationError({"message_client_id": "Required with a message."})
        return attrs


class FriendActivityMessageRequestSerializer(serializers.Serializer):
    """Request body for POST /v1/friends/pub-activity/<id>/messages."""

    client_id = serializers.UUIDField()
    body = serializers.CharField(max_length=300, trim_whitespace=True)


class FriendActivityChatPatchSerializer(serializers.Serializer):
    """Request body for PATCH /v1/friends/pub-activity/<id>/messages."""

    read_message_id = serializers.UUIDField(required=False)
    muted = serializers.BooleanField(required=False)


class FriendActivityReactionSerializer(serializers.Serializer):
    """Request body for POST /v1/friends/pub-activity/<id>/react (input only).

    A single ``cheers`` glyph today ("na zdraví"); the enum leaves room for more.
    """

    reaction = serializers.ChoiceField(choices=FriendActivityReaction.Kind.choices)


class BeerCheckInRequestSerializer(serializers.Serializer):
    """Request body for POST /v1/beer-checkins."""

    client_id = serializers.UUIDField()
    beer_name = serializers.CharField(max_length=120, trim_whitespace=True)
    brewery_name = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    beer_style = serializers.CharField(
        max_length=80,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    abv = serializers.DecimalField(
        max_digits=4,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=0,
        max_value=25,
    )
    quantity = serializers.IntegerField(required=False, default=1, min_value=1, max_value=99)
    price_czk = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=1000)
    rating = serializers.DecimalField(
        max_digits=3,
        decimal_places=1,
        required=False,
        allow_null=True,
        min_value=0,
        max_value=5,
    )
    tags = serializers.JSONField(required=False, allow_null=True, default=list)
    note = serializers.CharField(
        max_length=1000,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    pub_cache_key = serializers.CharField(
        max_length=12,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    pub_name = serializers.CharField(
        max_length=200,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    pub_city = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    visit_client_id = serializers.UUIDField(required=False, allow_null=True)
    visibility = serializers.ChoiceField(
        choices=BeerCheckIn.Visibility.choices,
        default=BeerCheckIn.Visibility.PRIVATE,
    )
    checked_in_at = serializers.DateTimeField(required=False, allow_null=True)
    occurred_at = serializers.DateTimeField(required=False, allow_null=True, write_only=True)
    ended_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate_tags(self, value: object) -> list[str]:
        return normalize_beer_checkin_tags(value)

    def validate(self, attrs: dict) -> dict:
        occurred_at = attrs.pop("occurred_at", None)
        if attrs.get("checked_in_at") is None and occurred_at is not None:
            attrs["checked_in_at"] = occurred_at
        checked_in_at = attrs.get("checked_in_at") or dj_timezone.now()
        ended_at = attrs.get("ended_at")
        if ended_at is not None and ended_at < checked_in_at:
            raise serializers.ValidationError({"ended_at": "ended_at must be greater than or equal to checked_in_at."})
        return attrs


class BeerCheckInReactionSerializer(serializers.Serializer):
    """Request body for POST /v1/beer-checkins/<id>/react."""

    reaction = serializers.ChoiceField(choices=BeerCheckInReaction.Kind.choices)


class BeerCheckInSerializer(serializers.ModelSerializer):
    """Beer diary check-in with compact owner and reaction state."""

    id = serializers.UUIDField(source="public_id", read_only=True)
    account = FriendProfileSerializer(read_only=True)
    tags = serializers.SerializerMethodField()
    reactions = serializers.SerializerMethodField()
    my_reaction = serializers.SerializerMethodField()
    beer_product_key = serializers.CharField(
        source="beer_product.key", read_only=True, allow_null=True
    )
    beer_brand_key = serializers.CharField(
        source="beer_product.brand.key", read_only=True, allow_null=True
    )

    class Meta:
        model = BeerCheckIn
        fields = [
            "id",
            "account",
            "client_id",
            "beer_name",
            "brewery_name",
            "beer_product_key",
            "beer_brand_key",
            "beer_style",
            "abv",
            "quantity",
            "price_czk",
            "rating",
            "tags",
            "note",
            "pub_cache_key",
            "pub_name",
            "pub_city",
            "visit_client_id",
            "visibility",
            "checked_in_at",
            "ended_at",
            "reactions",
            "my_reaction",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_tags(self, obj: BeerCheckIn) -> list[str]:
        return normalize_beer_checkin_tags(obj.tags)

    def get_reactions(self, obj: BeerCheckIn) -> dict:
        counts = {kind.value: 0 for kind in BeerCheckInReaction.Kind}
        for row in obj.reactions.all():
            if row.kind in counts:
                counts[row.kind] += 1
        return counts

    def get_my_reaction(self, obj: BeerCheckIn) -> str | None:
        account = self.context.get("account")
        if account is None:
            return None
        account_id = getattr(account, "pk", None)
        for row in obj.reactions.all():
            if row.account_id == account_id:
                return row.kind
        return None


class RatedBeerSerializer(serializers.Serializer):
    """The stars I gave a beer, without the rest of the check-in."""

    beer_name = serializers.CharField()
    brewery_name = serializers.CharField()
    beer_product_key = serializers.CharField(allow_null=True)
    rating = serializers.DecimalField(max_digits=3, decimal_places=1)
    updated_at = serializers.DateTimeField()


class PublishedNightRequestSerializer(serializers.Serializer):
    """Request body for POST /v1/nights."""

    client_id = serializers.CharField(max_length=128, trim_whitespace=True)
    drinking_day = serializers.DateField()
    started_at = serializers.DateTimeField()
    ended_at = serializers.DateTimeField()
    # PositiveSmallIntegerField stores up to 65,535. Keeping the wire contract
    # aligned with storage prevents a long offline evening from appearing
    # published locally and then being dropped permanently on a 400 retry.
    beer_count = serializers.IntegerField(min_value=0, max_value=65_535)
    wine_count = serializers.IntegerField(min_value=0, max_value=65_535)
    soft_drink_count = serializers.IntegerField(min_value=0, max_value=65_535)
    shot_count = serializers.IntegerField(min_value=0, max_value=65_535)
    pub_names = serializers.ListField(
        child=serializers.CharField(max_length=80, trim_whitespace=True, allow_blank=False),
        max_length=5,
    )
    city = serializers.CharField(
        max_length=120,
        required=False,
        allow_null=True,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    duration_minutes = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
    )
    title = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
    )
    roast_line = serializers.CharField(
        max_length=280,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
    )
    roast_basis = serializers.CharField(
        max_length=280,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
    )
    # Transient proof used to validate every referenced participant/photo/game.
    # The join code is never copied into PublishedNight or returned in a feed.
    party_code = serializers.CharField(
        max_length=8,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
        write_only=True,
    )
    participant_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        max_length=8,
    )
    photo_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        max_length=6,
    )
    game_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        max_length=3,
    )
    visibility = serializers.ChoiceField(choices=PublishedNight.Visibility.choices)
    updated_at = serializers.DateTimeField()

    def validate(self, attrs: dict) -> dict:
        if attrs["ended_at"] < attrs["started_at"]:
            raise serializers.ValidationError(
                {"ended_at": "ended_at must be greater than or equal to started_at."}
            )
        count_fields = ("beer_count", "wine_count", "soft_drink_count", "shot_count")
        if not any(attrs[field] for field in count_fields):
            raise serializers.ValidationError(
                {"non_field_errors": ["A published night must contain at least one drink."]}
            )
        attrs["city"] = attrs.get("city") or ""
        for field in ("participant_ids", "photo_ids", "game_ids"):
            if field in attrs:
                attrs[field] = list(dict.fromkeys(attrs[field]))
        if any(attrs.get(field) for field in ("participant_ids", "game_ids")):
            if not (attrs.get("party_code") or "").strip():
                raise serializers.ValidationError(
                    {"party_code": "party_code is required for shared snapshot references."}
                )
        if "roast_line" in attrs and not attrs["roast_line"]:
            # Clearing a roast must not leave its old explanation behind.
            attrs["roast_basis"] = ""
        return attrs


class PublishedNightCommentRequestSerializer(serializers.Serializer):
    """One idempotent, bounded comment write."""

    client_id = serializers.UUIDField()
    body = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate_body(self, value: str) -> str:
        if not value.strip():
            raise serializers.ValidationError("Comment must not be empty.")
        return value


class PublishedNightFeedQuerySerializer(serializers.Serializer):
    """Query parameters for GET /v1/nights/feed."""

    scope = serializers.ChoiceField(choices=("friends", "global"), default="global")
    mine = serializers.BooleanField(required=False, default=False)
    author = serializers.UUIDField(required=False)
    public_author = serializers.UUIDField(required=False)
    pub = serializers.CharField(required=False, max_length=80, trim_whitespace=True)
    cursor = serializers.CharField(required=False, allow_blank=True, default="")
    limit = serializers.IntegerField(required=False, min_value=1, max_value=30, default=30)

    def validate(self, attrs: dict) -> dict:
        if attrs.get("public_author") is not None and (
            attrs.get("author") is not None or attrs.get("mine")
        ):
            raise serializers.ValidationError(
                "public_author cannot be combined with author or mine."
            )
        return attrs


class PublishedNightPage:
    """Story rows for a whole page of nights, loaded in a fixed number of queries."""

    def __init__(self, nights: list[PublishedNight], viewer: Account | None):
        author_ids = {night.account_id for night in nights}
        participant_refs = {str(value) for night in nights for value in night.participant_ids or ()}
        self.participants = (
            {
                str(row.public_id): row
                for row in Account.objects.filter(
                    public_id__in=participant_refs,
                    status=Account.Status.ACTIVE,
                    ghost_mode=False,
                    share_drinks_with_parta=True,
                )
            }
            if participant_refs
            else {}
        )
        self.people: set[int] = set()
        self.accepted: set[tuple[int, int]] = set()
        self.blocked: set[tuple[int, int]] = set()
        if self.participants:
            self.people = author_ids | {row.pk for row in self.participants.values()}
            if viewer is not None:
                self.people.add(viewer.pk)
            self.accepted = {
                tuple(sorted(pair))
                for pair in Friendship.objects.filter(
                    status=Friendship.Status.ACCEPTED,
                    requester_id__in=self.people,
                    recipient_id__in=self.people,
                ).values_list("requester_id", "recipient_id")
            }
            self.blocked = {
                tuple(sorted(pair))
                for pair in FriendBlock.objects.filter(
                    blocker_id__in=self.people,
                    blocked_id__in=self.people,
                ).values_list("blocker_id", "blocked_id")
            }

        shared = BeerPhoto.objects.filter(
            account_id__in=author_ids,
            visibility__in=(BeerPhoto.Visibility.FRIENDS, BeerPhoto.Visibility.PUBLIC),
        )
        photo_refs = {str(value) for night in nights for value in night.photo_ids or ()}
        self.photos_by_reference: dict[tuple[int, str], BeerPhoto] = {}
        if photo_refs:
            for row in shared.filter(Q(public_id__in=photo_refs) | Q(client_id__in=photo_refs)):
                self.photos_by_reference[(row.account_id, str(row.public_id))] = row
                self.photos_by_reference[(row.account_id, str(row.client_id))] = row
        windows = Q()
        for night in nights:
            if not night.photo_ids and not night.hide_photos:
                windows |= Q(account_id=night.account_id, taken_at__range=_hero_photo_window(night))
        self.window_photos = (
            list(shared.filter(windows).order_by("-taken_at", "-pk")) if windows else []
        )

        game_refs = {str(value) for night in nights for value in night.game_ids or ()}
        self.games = (
            {
                (row.started_by_id, str(row.public_id)): row
                for row in PartyGame.objects.filter(
                    public_id__in=game_refs, started_by_id__in=author_ids
                )
            }
            if game_refs
            else {}
        )

    def knows(self, pair: tuple[int, int]) -> bool:
        return pair[0] in self.people and pair[1] in self.people

    def window_photo_rows(self, night: PublishedNight) -> list[BeerPhoto]:
        start, end = _hero_photo_window(night)
        return [
            row
            for row in self.window_photos
            if row.account_id == night.account_id and start <= row.taken_at <= end
        ][:6]


def _hero_photo_window(night: PublishedNight):
    # Same window as the app's photo pick: a photo is often taken just
    # before the first logged beer or while rating after the last one.
    return (night.started_at - timedelta(hours=1), night.ended_at + timedelta(hours=3))


class PublishedNightListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        nights = list(data.all() if hasattr(data, "all") else data)
        self.context["night_page"] = PublishedNightPage(nights, self.context.get("account"))
        return super().to_representation(nights)


class PublishedNightSerializer(serializers.ModelSerializer):
    """Published-night wire shape with viewer-specific reaction state."""

    id = serializers.UUIDField(source="public_id", read_only=True)
    author = FriendProfileSerializer(source="account", read_only=True)
    rounds = serializers.SerializerMethodField()
    my_round = serializers.SerializerMethodField()
    is_mine = serializers.SerializerMethodField()
    participants = serializers.SerializerMethodField()
    hero_photos = serializers.SerializerMethodField()
    hero_games = serializers.SerializerMethodField()
    comment_count = serializers.SerializerMethodField()

    class Meta:
        model = PublishedNight
        fields = [
            "id",
            "client_id",
            "author",
            "drinking_day",
            "started_at",
            "ended_at",
            "beer_count",
            "wine_count",
            "soft_drink_count",
            "shot_count",
            "pub_names",
            "city",
            "duration_minutes",
            "title",
            "roast_line",
            "roast_basis",
            "participants",
            "hero_photos",
            "hero_games",
            "visibility",
            "created_at",
            "rounds",
            "my_round",
            "is_mine",
            "comment_count",
        ]
        read_only_fields = fields
        list_serializer_class = PublishedNightListSerializer

    def _is_mine(self, obj: PublishedNight) -> bool:
        account = self.context.get("account")
        return account is not None and obj.account_id == getattr(account, "pk", None)

    def get_rounds(self, obj: PublishedNight) -> int:
        annotated = getattr(obj, "rounds_count", None)
        return int(annotated) if annotated is not None else obj.rounds.count()

    def get_my_round(self, obj: PublishedNight) -> bool:
        return bool(getattr(obj, "viewer_has_round", False))

    def get_is_mine(self, obj: PublishedNight) -> bool:
        return self._is_mine(obj)

    def _viewer(self):
        return self.context.get("account")

    def _blocked_between(self, first_id: int, second_id: int) -> bool:
        pair = tuple(sorted((first_id, second_id)))
        viewer = self._viewer()
        viewer_id = getattr(viewer, "pk", None)
        if viewer_id in pair and "viewer_blocked_ids" in self.context:
            other_id = pair[0] if pair[1] == viewer_id else pair[1]
            return other_id in self.context["viewer_blocked_ids"]
        page = self.context.get("night_page")
        if page is not None and page.knows(pair):
            return pair in page.blocked
        memo = getattr(self, "_blocked_between_memo", None)
        if memo is None:
            memo = self._blocked_between_memo = {}
        if pair not in memo:
            memo[pair] = FriendBlock.objects.filter(
                Q(blocker_id=first_id, blocked_id=second_id)
                | Q(blocker_id=second_id, blocked_id=first_id)
            ).exists()
        return memo[pair]

    def _accepted_between(self, first_id: int, second_id: int) -> bool:
        pair = tuple(sorted((first_id, second_id)))
        viewer = self._viewer()
        viewer_id = getattr(viewer, "pk", None)
        # NOTE: viewer_accepted_friend_ids comes from _accepted_friend_ids and
        # therefore also requires the counterpart to be an ACTIVE account; the
        # memoized query below does not. Every current call site pre-filters
        # counterparts to ACTIVE, so the two paths agree — keep it that way.
        if viewer_id in pair and "viewer_accepted_friend_ids" in self.context:
            other_id = pair[0] if pair[1] == viewer_id else pair[1]
            return other_id in self.context["viewer_accepted_friend_ids"]
        page = self.context.get("night_page")
        if page is not None and page.knows(pair):
            return pair in page.accepted
        memo = getattr(self, "_accepted_between_memo", None)
        if memo is None:
            memo = self._accepted_between_memo = {}
        if pair not in memo:
            memo[pair] = Friendship.objects.filter(
                Q(requester_id=first_id, recipient_id=second_id)
                | Q(requester_id=second_id, recipient_id=first_id),
                status=Friendship.Status.ACCEPTED,
            ).exists()
        return memo[pair]

    def _may_see_social_snapshot(self, obj: PublishedNight) -> bool:
        viewer = self._viewer()
        if viewer is None:
            return False
        if viewer.pk == obj.account_id:
            return True
        return (
            not self._blocked_between(viewer.pk, obj.account_id)
            and self._accepted_between(viewer.pk, obj.account_id)
        )

    def get_participants(self, obj: PublishedNight) -> list[dict]:
        if not obj.participant_ids or not self._may_see_social_snapshot(obj):
            return []
        viewer = self._viewer()
        requested = [str(value) for value in obj.participant_ids]
        page = self.context.get("night_page")
        if page is not None:
            rows = [page.participants[value] for value in requested if value in page.participants]
        else:
            rows = Account.objects.filter(
                public_id__in=requested,
                status=Account.Status.ACTIVE,
                ghost_mode=False,
                share_drinks_with_parta=True,
            )
        visible = {
            str(row.public_id): row
            for row in rows
            if row.pk != obj.account_id
            and self._accepted_between(row.pk, obj.account_id)
            and (
                viewer.pk in (obj.account_id, row.pk)
                or self._accepted_between(row.pk, viewer.pk)
            )
            and not self._blocked_between(row.pk, viewer.pk)
            and not self._blocked_between(row.pk, obj.account_id)
        }
        ordered = [visible[value] for value in requested if value in visible]
        return FriendProfileSerializer(ordered, many=True, context=self.context).data

    def _hero_photo_rows(self, obj: PublishedNight) -> list[BeerPhoto]:
        page = self.context.get("night_page")
        if page is not None:
            if not obj.photo_ids:
                return page.window_photo_rows(obj)
            return [
                page.photos_by_reference[(obj.account_id, str(value))]
                for value in obj.photo_ids
                if (obj.account_id, str(value)) in page.photos_by_reference
            ]
        shared = BeerPhoto.objects.filter(
            account_id=obj.account_id,
            visibility__in=(BeerPhoto.Visibility.FRIENDS, BeerPhoto.Visibility.PUBLIC),
        )
        if not obj.photo_ids:
            return list(
                shared.filter(taken_at__range=_hero_photo_window(obj)).order_by("-taken_at", "-pk")[:6]
            )
        requested = [str(value) for value in obj.photo_ids]
        by_reference = {}
        for row in shared.filter(Q(public_id__in=requested) | Q(client_id__in=requested)):
            by_reference[str(row.public_id)] = row
            by_reference[str(row.client_id)] = row
        return [by_reference[value] for value in requested if value in by_reference]

    def get_hero_photos(self, obj: PublishedNight) -> list[dict]:
        if obj.hide_photos or not self._may_see_social_snapshot(obj):
            return []
        result = []
        seen = set()
        for row in self._hero_photo_rows(obj):
            if row.pk in seen:
                continue
            image_url = _photo_image_url(row.image, self.context.get("request"))
            if not image_url:
                continue
            seen.add(row.pk)
            result.append(
                {
                    "id": str(row.public_id),
                    "image_url": image_url,
                    "caption": row.caption,
                }
            )
        return result

    def get_hero_games(self, obj: PublishedNight) -> list[dict]:
        if not obj.game_ids:
            return []
        requested = [str(value) for value in obj.game_ids]
        page = self.context.get("night_page")
        if page is not None:
            by_id = {
                value: page.games[(obj.account_id, value)]
                for value in requested
                if (obj.account_id, value) in page.games
            }
        else:
            rows = PartyGame.objects.filter(public_id__in=requested, started_by=obj.account)
            by_id = {str(row.public_id): row for row in rows}
        return [
            {
                "id": value,
                "catalog_key": by_id[value].catalog_key,
                "name": by_id[value].name,
                "scoring": by_id[value].scoring,
            }
            for value in requested
            if value in by_id
        ]

    def get_comment_count(self, obj: PublishedNight) -> int:
        annotated = getattr(obj, "comments_count", None)
        if annotated is not None:
            return int(annotated)
        viewer = self._viewer()
        comments = obj.comments.filter(
            is_removed=False,
            account__status=Account.Status.ACTIVE,
        )
        if viewer is not None:
            blocked = FriendBlock.objects.filter(
                Q(blocker=viewer) | Q(blocked=viewer)
            ).values_list("blocker_id", "blocked_id")
            blocked_ids = {
                blocked_id if blocker_id == viewer.pk else blocker_id
                for blocker_id, blocked_id in blocked
            }
            comments = comments.exclude(account_id__in=blocked_ids)
        return comments.count()

    def to_representation(self, instance: PublishedNight) -> dict:
        representation = super().to_representation(instance)
        if not self._is_mine(instance):
            representation.pop("client_id", None)
        return representation


class PublishedNightCommentSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="public_id", read_only=True)
    author = FriendProfileSerializer(source="account", read_only=True)
    is_mine = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = PublishedNightComment
        fields = ["id", "author", "body", "created_at", "is_mine", "can_delete"]
        read_only_fields = fields

    def _viewer_id(self):
        viewer = self.context.get("account")
        return getattr(viewer, "pk", None)

    def get_is_mine(self, obj: PublishedNightComment) -> bool:
        return obj.account_id == self._viewer_id()

    def get_can_delete(self, obj: PublishedNightComment) -> bool:
        viewer_id = self._viewer_id()
        return viewer_id is not None and viewer_id in (obj.account_id, obj.night.account_id)


def _photo_image_url(image_field, request) -> str | None:
    """Absolute media URL for a stored photo, mirroring the avatar URL style.

    Unlike avatars there is NO ``?v=`` cache-bust: the storage path embeds the
    photo's immutable uuid and the file is written once and never re-encoded,
    so long immutable caching is exactly right.
    """
    if not image_field:
        return None
    try:
        url = image_field.url
    except (ValueError, AttributeError):
        return None
    if request is not None:
        url = request.build_absolute_uri(url)
    return url


class BeerPhotoUploadSerializer(serializers.Serializer):
    """Form fields for POST /v1/beer-photos (the ``image`` file part is read
    from request.FILES by the view, like the avatar upload)."""

    client_id = serializers.UUIDField()
    caption = serializers.CharField(
        max_length=280,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    pub_cache_key = serializers.CharField(
        max_length=12,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    pub_name = serializers.CharField(
        max_length=200,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    pub_city = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    visibility = serializers.ChoiceField(
        choices=BeerPhoto.Visibility.choices,
        default=BeerPhoto.Visibility.FRIENDS,
    )
    beer_name = serializers.CharField(
        max_length=200,
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=True,
    )
    taken_at = serializers.DateTimeField(required=False, allow_null=True)
    # Best-effort association only. An ended/foreign table must never reject
    # the photo itself when an offline upload finally reaches the server.
    party_code = serializers.CharField(
        max_length=6,
        required=False,
        allow_blank=True,
        allow_null=True,
        trim_whitespace=True,
    )

    def validate_taken_at(self, value):
        if value is None:
            return None
        # taken_at drives the diary ordering; a wrong client clock must not pin
        # a photo above newer ones forever, so future stamps clamp to now.
        return min(value, dj_timezone.now())


class BeerPhotoSerializer(serializers.ModelSerializer):
    """One beer diary photo. Empty pub tags serialize as null (not ""), and
    ``in_contest`` reads the view's Exists annotation against the current OPEN
    round (defaults False when the view did not annotate)."""

    id = serializers.UUIDField(source="public_id", read_only=True)
    image_url = serializers.SerializerMethodField()
    thumb_url = serializers.SerializerMethodField()
    pub_cache_key = serializers.SerializerMethodField()
    pub_name = serializers.SerializerMethodField()
    pub_city = serializers.SerializerMethodField()
    in_contest = serializers.SerializerMethodField()
    beer_name = serializers.SerializerMethodField()
    beer_key = serializers.SerializerMethodField()

    class Meta:
        model = BeerPhoto
        fields = [
            "id",
            "client_id",
            "image_url",
            "thumb_url",
            "caption",
            "pub_cache_key",
            "pub_name",
            "pub_city",
            "visibility",
            "taken_at",
            "created_at",
            "in_contest",
            "beer_name",
            "beer_key",
        ]
        read_only_fields = fields

    def get_beer_name(self, obj: BeerPhoto) -> str | None:
        return obj.beer_name or None

    def get_beer_key(self, obj: BeerPhoto) -> str | None:
        return obj.beer_key or None

    def get_image_url(self, obj: BeerPhoto) -> str | None:
        return _photo_image_url(obj.image, self.context.get("request"))

    def get_thumb_url(self, obj: BeerPhoto) -> str | None:
        return _photo_image_url(obj.thumbnail, self.context.get("request"))

    def get_pub_cache_key(self, obj: BeerPhoto) -> str | None:
        return obj.pub_cache_key or None

    def get_pub_name(self, obj: BeerPhoto) -> str | None:
        return obj.pub_name or None

    def get_pub_city(self, obj: BeerPhoto) -> str | None:
        return obj.pub_city or None

    def get_in_contest(self, obj: BeerPhoto) -> bool:
        return bool(getattr(obj, "in_contest", False))


class BeerPhotoFeedAccountSerializer(FriendProfileSerializer):
    """Compact author block for the friends beer-photo feed."""

    class Meta:
        model = Account
        fields = ["nickname", "display_name", "avatar_url"]
        read_only_fields = fields


class FriendsBeerPhotoFeedSerializer(BeerPhotoSerializer):
    """Beer photo payload extended additively with its author."""

    account = BeerPhotoFeedAccountSerializer(read_only=True)

    class Meta(BeerPhotoSerializer.Meta):
        fields = [*BeerPhotoSerializer.Meta.fields, "account"]
        read_only_fields = fields


class PhotoContestAccountSerializer(FriendProfileSerializer):
    """Contest author block: the beer-checkin feed's author shape (nickname /
    display_name / avatar_url via FriendProfileSerializer) keyed ``public_id``
    per the contest wire contract."""

    id = None  # remove the inherited "id" alias; the contest wire uses public_id

    class Meta:
        model = Account
        fields = ["public_id", "nickname", "display_name", "avatar_url"]
        read_only_fields = fields


class PhotoContestSerializer(serializers.ModelSerializer):
    """Compact contest-round block for GET /v1/photo-contest."""

    id = serializers.UUIDField(source="public_id", read_only=True)

    class Meta:
        model = PhotoContest
        fields = ["id", "period_start", "period_end", "status"]
        read_only_fields = fields


class PhotoContestEntrySerializer(serializers.ModelSerializer):
    """One contest entry with its author, photo payload and live vote state.

    ``votes`` reads the view's ``vote_count`` annotation (one aggregate, no
    N+1); ``my_vote`` / ``is_mine`` need ``context['my_vote_entry_pk']`` /
    ``context['account']``.
    """

    id = serializers.UUIDField(source="public_id", read_only=True)
    account = PhotoContestAccountSerializer(read_only=True)
    photo_id = serializers.UUIDField(source="photo.public_id", read_only=True)
    image_url = serializers.SerializerMethodField()
    thumb_url = serializers.SerializerMethodField()
    caption = serializers.CharField(source="photo.caption", read_only=True)
    pub_name = serializers.SerializerMethodField()
    pub_city = serializers.SerializerMethodField()
    beer_name = serializers.SerializerMethodField()
    votes = serializers.SerializerMethodField()
    my_vote = serializers.SerializerMethodField()
    is_mine = serializers.SerializerMethodField()

    class Meta:
        model = PhotoContestEntry
        fields = [
            "id",
            "account",
            "photo_id",
            "image_url",
            "thumb_url",
            "caption",
            "pub_name",
            "pub_city",
            "beer_name",
            "votes",
            "my_vote",
            "is_mine",
            "created_at",
        ]
        read_only_fields = fields

    def get_beer_name(self, obj: PhotoContestEntry) -> str | None:
        return obj.photo.beer_name or None

    def get_image_url(self, obj: PhotoContestEntry) -> str | None:
        return _photo_image_url(obj.photo.image, self.context.get("request"))

    def get_thumb_url(self, obj: PhotoContestEntry) -> str | None:
        return _photo_image_url(obj.photo.thumbnail, self.context.get("request"))

    def get_pub_name(self, obj: PhotoContestEntry) -> str | None:
        return obj.photo.pub_name or None

    def get_pub_city(self, obj: PhotoContestEntry) -> str | None:
        return obj.photo.pub_city or None

    def get_votes(self, obj: PhotoContestEntry) -> int:
        return int(getattr(obj, "vote_count", 0) or 0)

    def get_my_vote(self, obj: PhotoContestEntry) -> bool:
        voted = self.context.get("my_vote_entry_pks")
        if voted is not None:
            return obj.pk in voted
        return self.context.get("my_vote_entry_pk") == obj.pk

    def get_is_mine(self, obj: PhotoContestEntry) -> bool:
        account = self.context.get("account")
        return account is not None and obj.account_id == getattr(account, "pk", None)


class PhotoContestWinnerSerializer(serializers.ModelSerializer):
    """One top-3 result of a CLOSED round (``last_results.winners``)."""

    rank = serializers.IntegerField(source="final_rank", read_only=True)
    account = PhotoContestAccountSerializer(read_only=True)
    image_url = serializers.SerializerMethodField()
    thumb_url = serializers.SerializerMethodField()
    caption = serializers.CharField(source="photo.caption", read_only=True)
    votes = serializers.IntegerField(source="final_votes", read_only=True)

    class Meta:
        model = PhotoContestEntry
        fields = ["rank", "account", "image_url", "thumb_url", "caption", "votes"]
        read_only_fields = fields

    def get_image_url(self, obj: PhotoContestEntry) -> str | None:
        return _photo_image_url(obj.photo.image, self.context.get("request"))

    def get_thumb_url(self, obj: PhotoContestEntry) -> str | None:
        return _photo_image_url(obj.photo.thumbnail, self.context.get("request"))


class PhotoContestEnterSerializer(serializers.Serializer):
    """Request body for POST /v1/photo-contest/entries.

    Released clients omit ``add`` and keep the replace semantics (one entry per
    round). ``add=true`` keeps the caller's other entries in the round.
    """

    photo_id = serializers.UUIDField()
    add = serializers.BooleanField(required=False, default=False)


class PhotoContestVoteSerializer(serializers.Serializer):
    """Request body for POST /v1/photo-contest/vote."""

    entry_id = serializers.UUIDField()


class FriendBlockRequestSerializer(serializers.Serializer):
    """Request body for POST /v1/friends/blocks (input only)."""

    account_id = serializers.UUIDField()


class FriendSettingsPatchSerializer(serializers.Serializer):
    """PATCH body for friend social settings."""

    ghost_mode = serializers.BooleanField(required=False)
    share_drinks_with_parta = serializers.BooleanField(required=False)
    share_spend_with_parta = serializers.BooleanField(required=False)
    quiet_hours_enabled = serializers.BooleanField(required=False)
    quiet_hours_start = serializers.IntegerField(required=False, min_value=0, max_value=23)
    quiet_hours_end = serializers.IntegerField(required=False, min_value=0, max_value=23)


class FriendDrinkFeedQuerySerializer(serializers.Serializer):
    """Query parameters for the bounded automatic party drink feed."""

    cursor = serializers.CharField(required=False, allow_blank=True, max_length=512)
    limit = serializers.IntegerField(required=False, default=20, min_value=1, max_value=50)


class FriendPubActivitySerializer(serializers.ModelSerializer):
    """Active friend pub status exposed to accepted friends.

    ``responses`` summarises the svolávací-smyčka roster: per-bucket counts plus
    up to 8 GOING responders' compact profiles. ``my_response`` is the requesting
    account's own RSVP (needs ``context['account']``). Both rely on the view
    prefetching ``responses__account`` to keep the roster N+1-free.
    """

    id = serializers.UUIDField(source="public_id", read_only=True)
    account = FriendProfileSerializer(read_only=True)
    responses = serializers.SerializerMethodField()
    my_response = serializers.SerializerMethodField()
    reactions = serializers.SerializerMethodField()
    my_reaction = serializers.SerializerMethodField()
    chat = serializers.SerializerMethodField()

    class Meta:
        model = FriendPubActivity
        fields = [
            "id",
            "account",
            "cache_key",
            "name",
            "city",
            "external_id",
            "message",
            "kind",
            "scheduled_for",
            "started_at",
            "expires_at",
            "active",
            "responses",
            "my_response",
            "reactions",
            "my_reaction",
            "chat",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_chat(self, obj: FriendPubActivity) -> dict | None:
        """The last message and my unread count, or null while nobody wrote."""
        account = self.context.get("account")
        if account is None:
            return None
        from .parta_chat import chat_summaries

        summary = chat_summaries(account).get(obj.pk)
        if summary is None:
            return None
        last = summary["last"]
        return {
            "count": summary["count"],
            "unread": summary["unread"],
            "muted": summary["muted"],
            "last": {
                "account": FriendProfileSerializer(last.account, context=self.context).data,
                "is_mine": last.account_id == account.pk,
                "body": last.body,
                "created_at": serializers.DateTimeField().to_representation(last.created_at),
            },
        }

    def get_responses(self, obj: FriendPubActivity) -> dict:
        # Counts + GOING profiles computed in-Python over the prefetched rows so
        # one query feeds the whole dashboard roster.
        blocked_ids = self.context.get("blocked_ids") or set()
        rows = list(obj.responses.all())
        counts = {"going": 0, "maybe": 0, "cant": 0}
        going_accounts = []
        for row in rows:
            if row.response in counts:
                counts[row.response] += 1
            if row.response == FriendActivityResponse.Response.GOING:
                # Privacy: counts stay aggregate, but never expose the profile of a
                # GOING responder who scheduled deletion (status != ACTIVE), turned
                # on ghost mode, or is blocked by / blocking the caller — mirroring
                # how the rest of the social surface hides those accounts. account
                # is preloaded via the prefetch's select_related("account"), so
                # this stays N+1-free.
                responder = row.account
                if (
                    responder.status == Account.Status.ACTIVE
                    and not responder.ghost_mode
                    and responder.id not in blocked_ids
                ):
                    going_accounts.append(responder)
        going_accounts = going_accounts[:8]
        going_profiles = FriendProfileSerializer(
            going_accounts, many=True, context=self.context
        ).data
        return {
            "going": counts["going"],
            "maybe": counts["maybe"],
            "cant": counts["cant"],
            "going_profiles": going_profiles,
        }

    def get_my_response(self, obj: FriendPubActivity) -> str | None:
        account = self.context.get("account")
        if account is None:
            return None
        account_id = getattr(account, "pk", None)
        for row in obj.responses.all():
            if row.account_id == account_id:
                return row.response
        return None

    def get_reactions(self, obj: FriendPubActivity) -> dict:
        # Per-kind reaction counts, computed in-Python over the prefetched rows so
        # the whole dashboard stays N+1-free (the view prefetches ``reactions``).
        counts = {kind.value: 0 for kind in FriendActivityReaction.Kind}
        for row in obj.reactions.all():
            if row.kind in counts:
                counts[row.kind] += 1
        return counts

    def get_my_reaction(self, obj: FriendPubActivity) -> str | None:
        account = self.context.get("account")
        if account is None:
            return None
        account_id = getattr(account, "pk", None)
        for row in obj.reactions.all():
            if row.account_id == account_id:
                return row.kind
        return None


class FriendNotificationSerializer(serializers.ModelSerializer):
    """In-app friend notification feed item."""

    id = serializers.UUIDField(source="public_id", read_only=True)
    actor = FriendProfileSerializer(read_only=True)
    friendship_id = serializers.UUIDField(source="friendship.public_id", read_only=True)
    activity_id = serializers.UUIDField(source="activity.public_id", read_only=True)

    class Meta:
        model = FriendNotification
        fields = [
            "id",
            "kind",
            "title",
            "body",
            "actor",
            "friendship_id",
            "activity_id",
            "pub_cache_key",
            "pub_name",
            "read_at",
            "created_at",
        ]
        read_only_fields = fields


class FriendNotificationReadSerializer(serializers.Serializer):
    ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        max_length=100,
    )


class FriendInviteSerializer(serializers.ModelSerializer):
    """Output for GET /v1/friends/invite — my reusable invite code + links.

    The link/QR carries only the opaque ``code`` (no PII); ``url`` is the custom
    scheme deep link kept for released-client compatibility and ``web_url`` is the
    canonical public link suitable for sharing and QR scanners.
    """

    url = serializers.SerializerMethodField()
    web_url = serializers.SerializerMethodField()

    class Meta:
        model = FriendInviteCode
        fields = ["code", "url", "web_url", "expires_at"]
        read_only_fields = fields

    def get_url(self, obj: FriendInviteCode) -> str:
        return f"napivo://parta/pozvanka?code={obj.code}"

    def get_web_url(self, obj: FriendInviteCode) -> str:
        return f"{settings.PUBLIC_WEB_ORIGIN}/p/{obj.code}"


# ---------------------------------------------------------------------------
# Community contribution (POST /v1/pub-community)
# ---------------------------------------------------------------------------

# The 7 weekday keys the structured community hours dict must contain, in order.
_COMMUNITY_DAY_KEYS = ("mo", "tu", "we", "th", "fr", "sa", "su")
_MAX_INTERVALS_PER_DAY = 3
_MAX_BEERS = 12


def _validate_hhmm(value: str) -> str:
    """Validate a "HH:MM" 24-hour time string; return it unchanged or raise."""
    if not isinstance(value, str):
        raise serializers.ValidationError("Time must be a 'HH:MM' string.")
    parts = value.split(":")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        raise serializers.ValidationError(f"Invalid time {value!r}; expected 'HH:MM'.")
    hh, mm = int(parts[0]), int(parts[1])
    # Allow 24:00 as an end-of-day marker (OSM-legal); otherwise 00:00–23:59.
    if not (0 <= hh <= 24 and 0 <= mm <= 59) or (hh == 24 and mm != 0):
        raise serializers.ValidationError(f"Time out of range: {value!r}.")
    return f"{hh:02d}:{mm:02d}"


class CommunityBeerSerializer(serializers.Serializer):
    """A single beer-on-tap entry in a community contribution."""

    name = serializers.CharField(max_length=80, min_length=1, trim_whitespace=True)
    price_czk = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=BEER_PRICE_MIN_CZK,
        max_value=BEER_PRICE_MAX_CZK,
    )
    volume_ml = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=BEER_VOLUME_MIN_ML,
        max_value=BEER_VOLUME_MAX_ML,
    )

    def to_representation(self, instance: dict) -> dict:
        # Always emit the canonical shape with all three keys present.
        return {
            "name": instance.get("name"),
            "price_czk": instance.get("price_czk"),
            "volume_ml": instance.get("volume_ml"),
        }


class CommunityBeerChangeSerializer(serializers.Serializer):
    """One beer fixed or taken off a pub's menu.

    Newer apps send it next to the full ``beers`` list. The server applies just
    this change to the menu as it is now, so a list the app read earlier cannot
    drop or bring back beers someone else changed meanwhile. Older servers
    ignore the field and store ``beers`` as before.
    """

    action = serializers.ChoiceField(choices=("remove", "update"))
    # The row as the app saw it; matched like any menu row (beer_menu_identity).
    name = serializers.CharField(max_length=80, min_length=1, trim_whitespace=True)
    volume_ml = serializers.IntegerField(required=False, allow_null=True)
    # update only: the row's new price and, when sent, its new volume.
    price_czk = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=BEER_PRICE_MIN_CZK,
        max_value=BEER_PRICE_MAX_CZK,
    )
    new_volume_ml = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=BEER_VOLUME_MIN_ML,
        max_value=BEER_VOLUME_MAX_ML,
    )

    def validate(self, attrs: dict) -> dict:
        if attrs["action"] == "update" and attrs.get("price_czk") is None:
            raise serializers.ValidationError({"price_czk": "An update needs a price."})
        return attrs


class ScannedDrinkSerializer(serializers.Serializer):
    drink_type = serializers.ChoiceField(choices=DrinkLog.DrinkType.choices)
    name = serializers.CharField()
    price_czk = serializers.IntegerField(allow_null=True)
    volume_ml = serializers.IntegerField(allow_null=True)


class MenuScanResultSerializer(serializers.Serializer):
    """Response body for POST /v1/pub-menu-scan.

    ``beers`` preserves the released contract. ``drinks`` adds categorized
    beer/soft-drink/shot rows for new private logging flows; ``model`` is the
    vision model id that produced them.
    """

    beers = CommunityBeerSerializer(many=True)
    drinks = ScannedDrinkSerializer(many=True, required=False)
    model = serializers.CharField()


class BeerBrandSuggestQuerySerializer(serializers.Serializer):
    """Query parameters for GET /v1/beer-brands/suggest."""

    q = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=80,
        trim_whitespace=True,
    )
    brewery = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=80,
        trim_whitespace=True,
    )
    limit = serializers.IntegerField(required=False, min_value=1, max_value=20, default=12)
    # Optional search area. When present, beer names from nearby community
    # menus join the catalog suggestions as kind "menu". Released clients
    # never send it, so they only ever see catalog slugs.
    lat = serializers.FloatField(required=False, min_value=-90.0, max_value=90.0)
    lng = serializers.FloatField(required=False, min_value=-180.0, max_value=180.0)
    radius_km = serializers.FloatField(required=False, min_value=0.1, default=25.0)

    def validate(self, attrs: dict) -> dict:
        if ("lat" in attrs) != ("lng" in attrs):
            raise serializers.ValidationError(gettext("Pošli lat i lng zároveň."))
        attrs["radius_km"] = min(attrs["radius_km"], PUBS_NEAR_MAX_RADIUS_KM)
        return attrs


class BeerBrandSuggestionSerializer(serializers.Serializer):
    """A single beer autocomplete suggestion, product-first with brand metadata."""

    slug = serializers.CharField()
    name = serializers.CharField()
    kind = serializers.ChoiceField(choices=("product", "brand", "menu"))
    brand_slug = serializers.CharField()
    brand_name = serializers.CharField()


class PubCommunityRequestSerializer(PubInputSerializer):
    """Request body for POST /v1/pub-community.

    Inherits name/lat/lng/city (+ lat/lng bounds) from PubInputSerializer and
    adds the community payload. At least one of ``hours`` / ``beers`` must be
    given.
    """

    client_id = serializers.UUIDField()
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )
    # hours: dict of the 7 day keys → list of [start, end] pairs (validated in
    # validate_hours). beers: list of beer dicts (validated by the child
    # serializer + count in validate_beers).
    hours = serializers.DictField(required=False, allow_null=True)
    beers = CommunityBeerSerializer(many=True, required=False)
    # Optional for released clients: an old beer update must not reset this flag.
    beer_menu_rotates = serializers.BooleanField(required=False)
    # Optional: the one beer this write changes. When present the server applies
    # it to the current menu and `beers` is only what older servers store.
    beer_change = CommunityBeerChangeSerializer(required=False)
    # Sent by apps that keep every size in `beers`; released ones leave out
    # sizes they cannot show, and the server puts those back.
    beer_sizes_complete = serializers.BooleanField(required=False)

    def validate_hours(self, value: dict | None) -> dict | None:
        if value is None:
            return None
        keys = set(value.keys())
        expected = set(_COMMUNITY_DAY_KEYS)
        if keys != expected:
            raise serializers.ValidationError(
                f"hours must contain exactly the 7 day keys {list(_COMMUNITY_DAY_KEYS)}."
            )

        cleaned: dict[str, list] = {}
        for day in _COMMUNITY_DAY_KEYS:
            intervals = value[day]
            if not isinstance(intervals, list):
                raise serializers.ValidationError(
                    f"hours[{day!r}] must be a list of [start, end] pairs."
                )
            if len(intervals) > _MAX_INTERVALS_PER_DAY:
                raise serializers.ValidationError(
                    f"hours[{day!r}] allows at most {_MAX_INTERVALS_PER_DAY} intervals."
                )
            cleaned_intervals: list[list[str]] = []
            for pair in intervals:
                if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                    raise serializers.ValidationError(
                        f"hours[{day!r}] entries must be [start, end] pairs."
                    )
                start = _validate_hhmm(pair[0])
                end = _validate_hhmm(pair[1])
                if start == end:
                    raise serializers.ValidationError(
                        f"hours[{day!r}] interval {start}-{end} is empty (start == end)."
                    )
                # Overnight intervals (end < start) are intentionally allowed.
                cleaned_intervals.append([start, end])
            cleaned[day] = cleaned_intervals
        return cleaned

    def validate_beers(self, value: list) -> list:
        if len(value) > _MAX_BEERS:
            raise serializers.ValidationError(
                f"At most {_MAX_BEERS} beers may be submitted."
            )
        # Canonicalise every entry to all three keys so the stored JSON (and the
        # /v1/pub-hours read path) has a stable shape regardless of which
        # optional fields the client sent.
        # The view dedupes rows once a released app's left-out sizes are back.
        match_cache = self.context.get("beer_match_cache")
        return [normalize_beer_payload(beer, match_cache=match_cache) for beer in value]

    def validate(self, attrs: dict) -> dict:
        has_hours = attrs.get("hours") is not None
        # `beers` is absent when not sent; an explicit empty list still counts as
        # a beers contribution (it clears the list).
        has_beers = "beers" in attrs
        if not has_hours and not has_beers:
            raise serializers.ValidationError(
                "At least one of 'hours' or 'beers' must be provided."
            )
        if "beer_menu_rotates" in attrs and not has_beers:
            raise serializers.ValidationError(
                {"beer_menu_rotates": "This field may only be submitted with 'beers'."}
            )
        if "beer_change" in attrs and not has_beers:
            raise serializers.ValidationError(
                {"beer_change": "This field may only be submitted with 'beers'."}
            )
        return attrs


# ---------------------------------------------------------------------------
# Drink logging (POST /v1/drinks)
# ---------------------------------------------------------------------------


class PrivateVolumeField(serializers.Field):
    """Private drink volume that never rejects the drink.

    Offline queues drop a drink forever on 400, and a lost beer is worse than
    an unknown size: numbers round to whole ml, anything outside 10 ml to 3 l
    or not a number becomes null.
    """

    def __init__(self, **kwargs):
        super().__init__(required=False, allow_null=True, **kwargs)

    def to_internal_value(self, data):
        if isinstance(data, bool):
            return None
        try:
            value = round(float(data))
        except (TypeError, ValueError, OverflowError):
            return None
        return value if 10 <= value <= 3000 else None

    def to_representation(self, value):
        return value


def shot_volume(drink_type: str | None, volume_ml: int | None) -> int | None:
    """A shot above 200 ml is a mistyped size; keep the drink, drop the size."""
    if drink_type == DrinkLog.DrinkType.SHOT and volume_ml is not None and volume_ml > 200:
        return None
    return volume_ml


class DrinkItemSerializer(serializers.Serializer):
    """The named item inside a drink-log request.

    The wire key remains ``beer`` so released clients stay compatible. Private
    drinks keep real custom sizes from 10 ml to 3 l (shots up to 200 ml);
    any other size is stored as unknown instead of rejecting the drink.
    Beer sizes outside the public community-menu presets remain private.
    """

    # The counter also submits names selected from the 160-character product
    # catalogue; private history must accept what that catalogue returns.
    name = serializers.CharField(max_length=160, trim_whitespace=True)
    price_czk = serializers.IntegerField(required=False, min_value=1, max_value=1000)
    volume_ml = PrivateVolumeField()
    serving_type = serializers.ChoiceField(
        choices=DrinkLog.ServingType.choices,
        default=DrinkLog.ServingType.UNKNOWN,
    )


class DrinkRequestSerializer(PubInputSerializer):
    """Request body for POST /v1/drinks.

    Pub identity remains mandatory when ``place_context`` is ``pub``. Price is
    optional so quick-add clients can durably preserve the private drink; an
    unpriced drink is never published into the community menu. Outside a pub,
    pub identity fields are forbidden.
    Missing ``place_context`` and ``serving_type`` retain released-client
    defaults of ``pub`` and ``unknown``.
    """

    name = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
    )
    lat = serializers.FloatField(required=False, allow_null=True)
    lng = serializers.FloatField(required=False, allow_null=True)
    place_context = serializers.ChoiceField(
        choices=DrinkLog.PlaceContext.choices,
        default=DrinkLog.PlaceContext.PUB,
    )

    client_id = serializers.UUIDField()
    evening_client_id = serializers.UUIDField(required=False, allow_null=True)
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )
    drink_type = serializers.ChoiceField(
        choices=DrinkLog.DrinkType.choices,
        default=DrinkLog.DrinkType.BEER,
    )
    beer = DrinkItemSerializer()
    drank_at = serializers.DateTimeField(required=False, allow_null=True)
    # The shared evening this was drunk during, if the phone is in one.
    #
    # Never validated against a real evening here and never a reason to reject
    # the drink: the queue may flush hours later, into a night that has ended.
    # A drink that fails to link is still a drink — see DrinksView.
    party_code = serializers.CharField(
        max_length=6,
        required=False,
        allow_blank=True,
        allow_null=True,
        trim_whitespace=True,
    )

    def validate(self, attrs: dict) -> dict:
        place_context = attrs["place_context"]
        if place_context == DrinkLog.PlaceContext.PUB:
            required_errors = {}
            for field in ("name", "lat", "lng"):
                if attrs.get(field) in (None, ""):
                    required_errors[field] = "This field is required."
            if required_errors:
                raise serializers.ValidationError(required_errors)
        else:
            forbidden = {
                field: "This field must not be provided outside a pub."
                for field in ("name", "lat", "lng", "city", "external_id")
                if field in self.initial_data
            }
            if forbidden:
                raise serializers.ValidationError(forbidden)

        item = attrs["beer"]
        if attrs["drink_type"] == DrinkLog.DrinkType.BEER:
            normalized = normalize_beer_payload(
                item,
                match_cache=self.context.get("beer_match_cache"),
            )
            normalized["serving_type"] = item["serving_type"]
            attrs["beer"] = normalized
        else:
            # Keep non-beer names human-entered and avoid beer catalogue aliases.
            attrs["beer"] = {
                "name": item["name"],
                "price_czk": item.get("price_czk"),
                "volume_ml": shot_volume(attrs["drink_type"], item.get("volume_ml")),
                "serving_type": item["serving_type"],
            }
        return attrs


DRINK_PUB_MOVE_FIELDS = ("name", "lat", "lng", "city", "external_id")


class DrinkUpdateSerializer(_LatLngBoundsValidationMixin, serializers.Serializer):
    """Request body for PATCH /v1/drinks/<client_id>.

    The original released client only sends ``beer_name``. Newer clients may
    also correct the private type, price, volume and serving, move the drink to
    another time with ``drank_at``, and move a pub drink to another pub with
    ``name``, ``lat`` and ``lng`` sent together (plus optional ``city`` and
    ``external_id``, accepted exactly as POST accepts them).
    """

    beer_name = serializers.CharField(max_length=160, trim_whitespace=True, required=False)
    drink_type = serializers.ChoiceField(choices=DrinkLog.DrinkType.choices, required=False)
    price_czk = serializers.IntegerField(min_value=1, max_value=1000, required=False, allow_null=True)
    volume_ml = PrivateVolumeField()
    serving_type = serializers.ChoiceField(choices=DrinkLog.ServingType.choices, required=False)
    drank_at = serializers.DateTimeField(required=False)
    name = serializers.CharField(max_length=255, required=False)
    lat = serializers.FloatField(required=False)
    lng = serializers.FloatField(required=False)
    city = serializers.CharField(max_length=128, required=False, allow_null=True, allow_blank=True)
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )

    def validate_beer_name(self, value: str) -> str:
        if not value:
            raise serializers.ValidationError("Beer name must not be empty.")
        return value

    def validate(self, attrs: dict) -> dict:
        if not attrs:
            raise serializers.ValidationError("At least one drink field must be provided.")
        if any(field in attrs for field in DRINK_PUB_MOVE_FIELDS):
            missing = {
                field: "This field is required to move the drink to another pub."
                for field in ("name", "lat", "lng")
                if field not in attrs
            }
            if missing:
                raise serializers.ValidationError(missing)
        return attrs


# ---------------------------------------------------------------------------
# Pub ratings (PUT/GET /v1/pub-ratings, DELETE /v1/pub-ratings/<cache_key>)
# ---------------------------------------------------------------------------


class PubRatingRequestSerializer(PubInputSerializer):
    """Request body for PUT /v1/pub-ratings (upsert one private rating).

    Inherits lat/lng (+ bounds) and city from PubInputSerializer, but loosens
    ``name`` to optional/blank with a "" default — legacy ratings created before
    names were stored may not carry one. ``updated_at`` is the client's local
    updatedAt that drives last-write-wins.
    """

    # Override the inherited required name field: a rating may have no pub name.
    name = serializers.CharField(
        max_length=255, required=False, allow_null=True, allow_blank=True, default=""
    )
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )
    verdict = serializers.ChoiceField(
        choices=PubRating.Verdict.choices,
        required=False,
        allow_null=True,
        allow_blank=True,
    )
    tag = serializers.CharField(
        max_length=64, required=False, allow_null=True, allow_blank=True, trim_whitespace=True
    )
    note = serializers.CharField(
        max_length=280, required=False, allow_null=True, allow_blank=True, trim_whitespace=True
    )
    # Released apps never send stars or tags; a missing field keeps the stored value.
    stars = serializers.IntegerField(min_value=1, max_value=5, required=False, allow_null=True)
    tags = serializers.JSONField(required=False, allow_null=True)
    updated_at = serializers.DateTimeField()

    def validate_tags(self, value: object) -> list[str]:
        return normalize_pub_rating_tags(value)


# ---------------------------------------------------------------------------
# Pub favourites (PUT/GET /v1/pub-favorites, DELETE /v1/pub-favorites/<cache_key>)
# ---------------------------------------------------------------------------


class PubFavoriteRequestSerializer(PubInputSerializer):
    """Request body for PUT /v1/pub-favorites (save or remove one favourite).

    Same bounds as PubRatingRequestSerializer. ``favorite: false`` is the
    favourite's equivalent of an empty rating: a removal guarded by the same
    last-write-wins timestamp as a save.
    """

    name = serializers.CharField(
        max_length=255, required=False, allow_null=True, allow_blank=True, default=""
    )
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )
    favorite = serializers.BooleanField(required=False, default=True)
    updated_at = serializers.DateTimeField()


class PubVisitedMarkRequestSerializer(PubFavoriteRequestSerializer):
    """Request body for PUT /v1/pub-visited-marks: a favourite with its own flag and a city."""

    favorite = None
    visited = serializers.BooleanField(required=False, default=True)


class PubVisitDeleteRequestSerializer(serializers.Serializer):
    updated_at = serializers.DateTimeField(required=False)


class PubVisitRequestSerializer(PubInputSerializer):
    """Request body for POST /v1/pub-visits (push one explicit visit).

    Inherits name/lat/lng (+ bounds) and city from PubInputSerializer and adds
    the idempotency key, optional external id, and the visit's start/end times.
    """

    client_id = serializers.UUIDField()
    external_id = serializers.CharField(
        max_length=128,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )
    started_at = serializers.DateTimeField()
    ended_at = serializers.DateTimeField(required=False, allow_null=True)
    closed_at = serializers.DateTimeField(required=False, allow_null=True)
    updated_at = serializers.DateTimeField()
    # Best-effort association only; resolved by PubVisitView after validation.
    party_code = serializers.CharField(
        max_length=6,
        required=False,
        allow_blank=True,
        allow_null=True,
        trim_whitespace=True,
    )

    def validate(self, attrs: dict) -> dict:
        ended_at = attrs.get("ended_at")
        closed_at = attrs.get("closed_at")
        if ended_at is not None and ended_at < attrs["started_at"]:
            raise serializers.ValidationError(
                {"ended_at": "ended_at must be greater than or equal to started_at."}
            )
        if closed_at is not None and closed_at < attrs["started_at"]:
            raise serializers.ValidationError(
                {"closed_at": "closed_at must be greater than or equal to started_at."}
            )
        return attrs


class PubReportBlockedQuerySerializer(_LatLngBoundsValidationMixin, serializers.Serializer):
    """Query params for GET /v1/pub-reports/blocked."""

    lat = serializers.FloatField()
    lng = serializers.FloatField()
    radius_km = serializers.FloatField(required=False, min_value=0.1, max_value=100.0)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=500)
    cursor = serializers.IntegerField(required=False, min_value=1)


# Default radius for GET /v1/pubs/near when the client omits radius_km.
PUBS_NEAR_DEFAULT_RADIUS_KM = 25.0
# Hard ceiling on the requested radius (matches the largest Mapy bbox step).
PUBS_NEAR_MAX_RADIUS_KM = 100.0


class PubsNearQuerySerializer(_LatLngBoundsValidationMixin, serializers.Serializer):
    """Query params for GET /v1/pubs/near.

    radius_km is optional and clamped to (0, 100]; when omitted it defaults to
    PUBS_NEAR_DEFAULT_RADIUS_KM. lat/lng are bounds-checked like the other geo
    serializers.
    """

    lat = serializers.FloatField()
    lng = serializers.FloatField()
    radius_km = serializers.FloatField(required=False, allow_null=True)
    beer_brand = serializers.SlugField(
        required=False,
        allow_blank=True,
        max_length=80,
        trim_whitespace=True,
    )
    # Additive multi-select used by the redesigned pub list. Released clients
    # keep sending the scalar `beer_brand`; new clients send comma-separated
    # brand slugs and expect ANY-of matching.
    beer_brands = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=400,
        trim_whitespace=True,
    )
    amenities = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=400,
        trim_whitespace=True,
    )
    include_other_places = serializers.BooleanField(required=False, default=False)
    # Additive free-text filter over current community beer menus, for beers
    # outside the brand catalog. Released clients never send it.
    beer_name = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=80,
        trim_whitespace=True,
    )
    # Additive: pubs with at least one beer of this kind on their menu.
    # Released clients never send it.
    beer_kind = serializers.ChoiceField(choices=["craft"], required=False, allow_blank=True)

    def validate_radius_km(self, value: float | None) -> float:
        # Default when omitted/null; otherwise clamp into (0, 100]. A value <= 0
        # is rejected (a zero-radius search is meaningless); values above the cap
        # are clamped down rather than rejected, mirroring the client's max bbox.
        if value is None:
            return PUBS_NEAR_DEFAULT_RADIUS_KM
        if value <= 0:
            raise serializers.ValidationError("radius_km must be greater than 0.")
        return min(value, PUBS_NEAR_MAX_RADIUS_KM)

    def validate(self, attrs: dict) -> dict:
        # Ensure radius_km is always present in validated_data even when omitted
        # (validate_radius_km only runs when the field is supplied).
        attrs.setdefault("radius_km", PUBS_NEAR_DEFAULT_RADIUS_KM)
        if not attrs.get("beer_brand"):
            attrs.pop("beer_brand", None)
        beer_name = normalize_beer_text(attrs.pop("beer_name", ""))
        if beer_name:
            if len(beer_name) < 2:
                raise serializers.ValidationError(
                    {"beer_name": [gettext("Název piva musí mít aspoň 2 znaky.")]}
                )
            if attrs.get("beer_brand") or attrs.get("beer_brands"):
                raise serializers.ValidationError(
                    {"beer_name": [gettext("Název piva nejde kombinovat se značkami piva.")]}
                )
            attrs["beer_name"] = beer_name
        if attrs.get("beer_kind"):
            if beer_name or attrs.get("beer_brand") or attrs.get("beer_brands"):
                raise serializers.ValidationError(
                    {"beer_kind": [gettext("Druh piva nejde kombinovat s konkrétním pivem.")]}
                )
        else:
            attrs.pop("beer_kind", None)
        raw_beer_brands = attrs.get("beer_brands", "")
        if raw_beer_brands:
            keys = []
            seen = set()
            for raw_key in raw_beer_brands.split(","):
                key = raw_key.strip()
                if not key or key in seen:
                    continue
                if not re.fullmatch(r"[a-z0-9_-]+", key):
                    raise serializers.ValidationError(
                        {"beer_brands": ["Beer brand keys must be lowercase slugs."]}
                    )
                seen.add(key)
                keys.append(key)
            if keys:
                attrs["beer_brands"] = keys
            else:
                attrs.pop("beer_brands", None)
        else:
            attrs.pop("beer_brands", None)
        raw_amenities = attrs.get("amenities", "")
        if raw_amenities:
            keys = []
            seen = set()
            for raw_key in raw_amenities.split(","):
                key = raw_key.strip()
                if not key or key in seen:
                    continue
                if not re.fullmatch(r"[a-z0-9_]+", key):
                    raise serializers.ValidationError(
                        {"amenities": ["Amenity keys must be lowercase slugs."]}
                    )
                seen.add(key)
                keys.append(key)
            if keys:
                attrs["amenities"] = keys
            else:
                attrs.pop("amenities", None)
        else:
            attrs.pop("amenities", None)
        return attrs


TRANSIT_MAX_HOME_STOPS = 80
_TRANSIT_STOP_ID = re.compile(r"[A-Za-z0-9_.:-]{1,32}")


class TransitLastDirectQuerySerializer(_LatLngBoundsValidationMixin, serializers.Serializer):
    """Query params for GET /v1/transit/last-direct.

    ``to_stop_ids`` are the stops the app found near home; they stand in for the
    home location, so they are never logged or stored.
    """

    from_lat = serializers.FloatField()
    from_lng = serializers.FloatField()
    to_stop_ids = serializers.CharField(max_length=4000, trim_whitespace=True)

    validate_from_lat = _LatLngBoundsValidationMixin.validate_lat
    validate_from_lng = _LatLngBoundsValidationMixin.validate_lng

    def validate_to_stop_ids(self, value: str) -> list[str]:
        ids: list[str] = []
        for raw in value.split(","):
            stop_id = raw.strip()
            if not stop_id or stop_id in ids:
                continue
            if not _TRANSIT_STOP_ID.fullmatch(stop_id):
                raise serializers.ValidationError("Stop ids must be short GTFS stop ids.")
            if len(ids) == TRANSIT_MAX_HOME_STOPS:
                raise serializers.ValidationError(
                    f"Send at most {TRANSIT_MAX_HOME_STOPS} stop ids."
                )
            ids.append(stop_id)
        if not ids:
            raise serializers.ValidationError("Send at least one stop id.")
        return ids


class PubLocationLookupQuerySerializer(_LatLngBoundsValidationMixin, serializers.Serializer):
    """Query params for local-first pub name/address lookup endpoints."""

    query = serializers.CharField(max_length=150, trim_whitespace=True)
    pub_search = serializers.BooleanField(required=False, default=False)
    address_lookup = serializers.BooleanField(required=False, default=False)
    place_id = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=False,
        trim_whitespace=True,
    )
    lat = serializers.FloatField(required=False)
    lng = serializers.FloatField(required=False)

    def validate_query(self, value: str) -> str:
        if len(value) < 2:
            raise serializers.ValidationError("query must be at least 2 characters.")
        return value

    def validate(self, attrs: dict) -> dict:
        has_lat = "lat" in attrs
        has_lng = "lng" in attrs
        if has_lat != has_lng:
            raise serializers.ValidationError("lat and lng must be provided together.")
        return attrs


class PubLocationReverseGeocodeSerializer(
    _LatLngBoundsValidationMixin,
    serializers.Serializer,
):
    """An explicit map point that should be converted to a display address."""

    lat = serializers.FloatField()
    lng = serializers.FloatField()
    require_precise = serializers.BooleanField(required=False, default=False)


# ---------------------------------------------------------------------------
# Response serializers
# ---------------------------------------------------------------------------


class PubHoursResultSerializer(serializers.Serializer):
    """A single result entry in the response body.

    ``source`` is "community" when community-contributed hours overrode the
    firmy data, otherwise the firmy source ("firmy") or null. ``beers`` is
    always present: the community beer list, or an empty list when there is no
    community data. ``hours_json`` is the structured community hours (for client
    form prefill) when community hours exist, else null.
    """

    key = serializers.CharField()
    name = serializers.CharField()
    opening_hours = serializers.CharField(allow_null=True)
    isOpenNow = serializers.BooleanField(allow_null=True)
    nextChange = serializers.CharField(allow_null=True)  # ISO-8601 w/ Europe/Prague offset
    status = serializers.CharField()
    source = serializers.CharField(allow_null=True)
    confidence = serializers.FloatField(allow_null=True)
    rating = serializers.FloatField(allow_null=True)
    ratingCount = serializers.IntegerField(allow_null=True)
    ratingLabel = serializers.CharField(allow_null=True)
    hasGarden = serializers.BooleanField(allow_null=True)
    # Draft-beer classification: one of "pub" | "maybe" | "not_pub" | "unknown".
    # A pub with no PubHours row, or one we couldn't classify, is "unknown".
    # Non-empty community beers force "pub" (the community knows best).
    venueKind = serializers.CharField()
    beers = serializers.ListField(child=serializers.DictField(), default=list)
    # Additive lifecycle metadata. Older clients keep treating `beers` as the
    # current menu and safely ignore these fields.
    historical_beers = serializers.ListField(child=serializers.DictField(), default=list)
    beers_updated_at = serializers.DateTimeField(allow_null=True, required=False)
    beer_menu_rotates = serializers.BooleanField(required=False, default=False)
    hours_updated_at = serializers.DateTimeField(allow_null=True, required=False)
    beers_source = serializers.CharField(allow_null=True, required=False)
    beers_source_url = serializers.URLField(allow_null=True, required=False)
    hours_json = serializers.JSONField(allow_null=True, required=False)


class PubCommunityResponseSerializer(serializers.Serializer):
    """Response body for POST /v1/pub-community."""

    cache_key = serializers.CharField()
    hours = serializers.JSONField(allow_null=True)
    beers = serializers.ListField(child=serializers.DictField())
    historical_beers = serializers.ListField(child=serializers.DictField(), default=list)
    beers_updated_at = serializers.DateTimeField(allow_null=True, required=False)
    beer_menu_rotates = serializers.BooleanField(required=False, default=False)
    hours_updated_at = serializers.DateTimeField(allow_null=True, required=False)
    # Additive Mapér fields (older clients ignore them). `mapper` mirrors the
    # vote-PUT snapshot; null when XP awarding was skipped/failed.
    xp_awarded = serializers.IntegerField(required=False, default=0)
    mapper = serializers.DictField(required=False, allow_null=True)


class PubHoursResponseSerializer(serializers.Serializer):
    """Top-level response body for POST /v1/pub-hours."""

    results = PubHoursResultSerializer(many=True)


class PubReportSerializer(serializers.ModelSerializer):
    """Response body for a saved pub report."""

    class Meta:
        model = PubReport
        fields = [
            "id",
            "cache_key",
            "external_id",
            "name",
            "lat",
            "lng",
            "city",
            "address",
            "reason",
            "active",
            "created_at",
        ]
        read_only_fields = fields


class PubNameCorrectionSerializer(serializers.ModelSerializer):
    """Response body for a saved pub name correction."""

    class Meta:
        model = PubNameCorrection
        fields = [
            "id",
            "cache_key",
            "client_id",
            "external_id",
            "original_name",
            "suggested_name",
            "lat",
            "lng",
            "city",
            "address",
            "active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class UserAddedPubSerializer(serializers.ModelSerializer):
    """Response body for a community-added pub."""

    class Meta:
        model = UserAddedPub
        fields = [
            "id",
            "cache_key",
            "client_id",
            "name",
            "lat",
            "lng",
            "city",
            "address",
            "active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class FeedbackReportSerializer(serializers.ModelSerializer):
    """Response body for a saved feedback report."""

    class Meta:
        model = FeedbackReport
        fields = [
            "id",
            "client_id",
            "category",
            "message",
            "contact_type",
            "contact",
            "app_version",
            "platform",
            "os_version",
            "attachment_url",
            "status",
            "created_at",
        ]
        read_only_fields = fields


class ContentReportSerializer(serializers.ModelSerializer):
    """Response body for a saved abusive-content report."""

    target_account_id = serializers.UUIDField(source="target_account.public_id", read_only=True)

    class Meta:
        model = ContentReport
        fields = [
            "id",
            "target_account_id",
            "reason",
            "comment",
            "status",
            "created_at",
        ]
        read_only_fields = fields


class BlockedPubSerializer(serializers.Serializer):
    """A compact entry the mobile app can use to filter Mapy.cz results."""

    cache_key = serializers.CharField()
    external_id = serializers.CharField(allow_null=True)
    reason = serializers.CharField()


class BlockedPubsResponseSerializer(serializers.Serializer):
    """Top-level response body for GET /v1/pub-reports/blocked."""

    blocked = BlockedPubSerializer(many=True)


# ---------------------------------------------------------------------------
# Account serializers
# ---------------------------------------------------------------------------


class AccountRegisterSerializer(serializers.Serializer):
    """Request body for POST /v1/account."""

    device_id = serializers.CharField(max_length=64, min_length=1, trim_whitespace=True)

    def validate_device_id(self, value: str) -> str:
        # The client always generates a canonical lowercase UUID v4. We parse the
        # value and re-serialise it to the canonical hyphenated form
        # (str(uuid.UUID(...))) so non-canonical spellings of the SAME id —
        # uppercase, {braces}, a urn:uuid: prefix, or dash-less — collapse to one
        # value. Without this, device_id's UNIQUE key would treat each spelling as
        # a distinct account, so a re-POST in a different form would create a
        # duplicate row instead of idempotently recovering the existing one.
        # Enforcing UUID format also keeps the account-creation key space narrow —
        # a bare CharField would let an attacker spam arbitrary strings.
        try:
            canonical = uuid.UUID(value)
        except (ValueError, AttributeError, TypeError) as exc:
            raise serializers.ValidationError("device_id must be a valid UUID.") from exc
        return str(canonical)


class AccountSerializer(serializers.ModelSerializer):
    """Account fields returned by POST /v1/account. The raw ``token`` is NOT a
    model field (only its hash is stored), so the view injects it into the
    response separately."""

    id = serializers.UUIDField(source="public_id", read_only=True)

    class Meta:
        model = Account
        fields = ["id", "device_id", "hide_pub_names", "created_at"]


class AccountUsageSerializer(serializers.Serializer):
    """Nested usage block for coarse per-account telemetry counters."""

    walked_distance_m = serializers.IntegerField(read_only=True)


class AccountSettingsSerializer(serializers.Serializer):
    """Nested app settings block stored on the account."""

    mode = serializers.CharField(read_only=True)
    max_distance_km = serializers.FloatField(read_only=True, allow_null=True)
    price_currency = serializers.CharField(read_only=True)
    haptic_enabled = serializers.BooleanField(read_only=True)
    sound_enabled = serializers.BooleanField(read_only=True)
    hide_closed_pubs = serializers.BooleanField(read_only=True)
    hide_pub_names = serializers.BooleanField(read_only=True)
    marketing_emails_enabled = serializers.BooleanField(read_only=True)


class AccountSubscriptionSerializer(serializers.Serializer):
    """Read-only subscription/entitlement state attached to the account."""

    tier = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    platform = serializers.CharField(read_only=True, allow_blank=True)
    product_id = serializers.CharField(read_only=True, allow_blank=True)
    original_transaction_id = serializers.CharField(read_only=True, allow_blank=True)
    expires_at = serializers.DateTimeField(read_only=True, allow_null=True)
    updated_at = serializers.DateTimeField(read_only=True, allow_null=True)


class AccountStatsSerializer(serializers.Serializer):
    """Nested profile stats derived from account-owned drinks, visits and ratings."""

    total_beers = serializers.IntegerField(read_only=True)
    first_beer_at = serializers.DateTimeField(read_only=True, allow_null=True)
    distinct_pubs = serializers.IntegerField(read_only=True)
    ratings_count = serializers.IntegerField(read_only=True)
    total_spent_czk = serializers.IntegerField(read_only=True)
    max_visits_to_one_pub = serializers.IntegerField(read_only=True)


class AccountAchievementsSerializer(serializers.Serializer):
    """Server-derived achievement unlock state for the profile screen.

    The first three are the original drink/visit/rating badges; the five Mapér
    badges (§7.2) are additive — released apps ignore the unknown keys.
    """

    first_ten = serializers.BooleanField(read_only=True)
    regular = serializers.BooleanField(read_only=True)
    reviewer = serializers.BooleanField(read_only=True)
    # Mapér badges, derived from the stored AccountUsageStats counters (§7.2).
    first_map = serializers.BooleanField(read_only=True)
    explorer = serializers.BooleanField(read_only=True)
    cartographer = serializers.BooleanField(read_only=True)
    completionist = serializers.BooleanField(read_only=True)
    fact_machine = serializers.BooleanField(read_only=True)
    # FotoPivař: won a biweekly photo contest round (additive, like the Mapér set).
    foto_pivar = serializers.BooleanField(read_only=True)
    first_beer = serializers.BooleanField(read_only=True)
    century = serializers.BooleanField(read_only=True)
    pilgrim = serializers.BooleanField(read_only=True)
    stamgast = serializers.BooleanField(read_only=True)
    night_owl = serializers.BooleanField(read_only=True)
    taster = serializers.BooleanField(read_only=True)
    party_animal = serializers.BooleanField(read_only=True)
    chatar = serializers.BooleanField(read_only=True)
    pod_sirakem = serializers.BooleanField(read_only=True)
    lahvacovy_filozof = serializers.BooleanField(read_only=True)
    plechovkac = serializers.BooleanField(read_only=True)


class AccountMeSerializer(serializers.ModelSerializer):
    """Canonical account state returned by GET /v1/account/me and by every auth
    endpoint (with the raw ``token`` injected by the view). NEVER exposes a token.

    ``is_anonymous`` is True for a fresh device account with no credential yet;
    ``providers`` lists the sign-in methods ('email', 'google', 'apple') and
    drives the link/unlink UI.

    ``avatar_url`` is the ABSOLUTE media URL (so the mobile ``<Image>`` can load
    it) with a ``?v=<last_seen epoch>`` cache-bust — built only when the view
    passes ``context={'request': request}``. Without that context it degrades to
    a relative ``/media/`` path (never crashes), which is why every call site
    must thread the request.
    """

    id = serializers.UUIDField(source="public_id", read_only=True)
    email = serializers.SerializerMethodField()
    email_verified = serializers.SerializerMethodField()
    is_anonymous = serializers.SerializerMethodField()
    providers = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()
    has_avatar = serializers.SerializerMethodField()
    usage = serializers.SerializerMethodField()
    settings = serializers.SerializerMethodField()
    subscription = serializers.SerializerMethodField()
    stats = serializers.SerializerMethodField()
    achievements = serializers.SerializerMethodField()
    badge_progress = serializers.SerializerMethodField()
    mapper = serializers.SerializerMethodField()
    pivar = serializers.SerializerMethodField()
    ugc_consent = serializers.SerializerMethodField()

    class Meta:
        model = Account
        fields = [
            "id",
            "device_id",
            "nickname",
            "display_name",
            "avatar_url",
            "has_avatar",
            "is_public",
            "email",
            "email_verified",
            "providers",
            "is_anonymous",
            "status",
            "hide_pub_names",
            "settings",
            "subscription",
            "stats",
            "achievements",
            "badge_progress",
            "mapper",
            "pivar",
            "ugc_consent",
            "usage",
            "created_at",
            "last_seen_at",
            "share_default",
            "night_autopublish",
            "show_as_pub_regular",
        ]

    def _auth_snapshot(self, obj: Account) -> dict:
        """Load account credential/provider state once per serializer instance."""

        cache = getattr(self, "_auth_snapshot_cache", None)
        if cache is None:
            cache = {}
            self._auth_snapshot_cache = cache
        if obj.pk in cache:
            return cache[obj.pk]

        try:
            credential = obj.email_credential
        except EmailCredential.DoesNotExist:
            credential = None
        identities = list(obj.identities.order_by("pk").only("account_id", "provider", "email"))
        snapshot = {
            "credential": credential,
            "identities": identities,
        }
        cache[obj.pk] = snapshot
        return snapshot

    def get_email(self, obj: Account) -> str:
        snapshot = self._auth_snapshot(obj)
        credential = snapshot["credential"]
        if credential is not None:
            return credential.email
        for identity in snapshot["identities"]:
            if identity.email:
                return identity.email
        return ""

    def get_email_verified(self, obj: Account) -> bool:
        credential = self._auth_snapshot(obj)["credential"]
        return bool(credential and credential.email_verified)

    def get_is_anonymous(self, obj: Account) -> bool:
        snapshot = self._auth_snapshot(obj)
        return not (snapshot["credential"] or snapshot["identities"])

    def get_providers(self, obj: Account) -> list[str]:
        snapshot = self._auth_snapshot(obj)
        providers = ["email"] if snapshot["credential"] else []
        providers.extend(identity.provider for identity in snapshot["identities"])
        return providers

    def get_has_avatar(self, obj: Account) -> bool:
        return bool(obj.avatar)

    def get_avatar_url(self, obj: Account) -> str | None:
        """Absolute avatar URL + ?v=<last_seen epoch> cache-bust, or None.

        Null-guarded against a missing request context: if the view forgot to
        pass it, fall back to the relative storage URL rather than crashing
        (the absolute build is what mobile needs, so this should never happen in
        practice — see the context note in the serializer docstring)."""
        if not obj.avatar:
            return None
        try:
            url = obj.avatar.url
        except (ValueError, AttributeError):
            return None
        request = self.context.get("request")
        if request is not None:
            url = request.build_absolute_uri(url)
        # Cache-bust on last_seen_at so a fresh upload is fetched even behind an
        # immutable CDN cache. last_seen_at advances on every authenticated call.
        last_seen = getattr(obj, "last_seen_at", None)
        if last_seen is not None:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}v={int(last_seen.timestamp())}"
        return url

    def get_usage(self, obj: Account) -> dict:
        stats = getattr(obj, "usage_stats", None)
        walked = stats.walked_distance_m if stats is not None else 0
        return AccountUsageSerializer({"walked_distance_m": walked}).data

    def get_settings(self, obj: Account) -> dict:
        return AccountSettingsSerializer(
            {
                "mode": obj.compass_mode,
                "max_distance_km": obj.max_distance_km,
                "price_currency": obj.price_currency,
                "haptic_enabled": obj.haptic_enabled,
                "sound_enabled": obj.sound_enabled,
                "hide_closed_pubs": obj.hide_closed_pubs,
                "hide_pub_names": obj.hide_pub_names,
                "marketing_emails_enabled": obj.marketing_emails_enabled,
            }
        ).data

    def get_subscription(self, obj: Account) -> dict:
        return AccountSubscriptionSerializer(
            {
                "tier": obj.subscription_tier,
                "status": obj.subscription_status,
                "platform": obj.subscription_platform,
                "product_id": obj.subscription_product_id,
                "original_transaction_id": obj.subscription_original_transaction_id,
                "expires_at": obj.subscription_expires_at,
                "updated_at": obj.subscription_updated_at,
            }
        ).data

    def _stats_for(self, obj: Account) -> dict:
        cache = getattr(self, "_account_stats_cache", None)
        if cache is None:
            cache = {}
            self._account_stats_cache = cache
        if obj.pk not in cache:
            cache[obj.pk] = derive_account_profile_stats(obj)
        return cache[obj.pk]

    def get_stats(self, obj: Account) -> dict:
        return AccountStatsSerializer(self._stats_for(obj)).data

    def get_achievements(self, obj: Account) -> dict:
        stats = self._stats_for(obj)
        return AccountAchievementsSerializer(
            derive_account_achievements(obj, stats)
        ).data

    def get_badge_progress(self, obj: Account) -> dict:
        return derive_account_badge_progress(self._stats_for(obj))

    def get_mapper(self, obj: Account) -> dict:
        """The additive Mapér block (§7.2): derived level/title/progress from the
        stored ``mapper_xp`` + the raw counters + the level ladder + xp_rules so the
        client can render the meter and estimate optimistic level-ups locally."""
        stats = self._stats_for(obj)
        xp = stats["mapper_xp"]
        progress = maper_progress(xp)
        # Wire field names are the locked canonical contract (§7.2): the GET /me
        # block uses ``xp`` / ``distinct_mapped_pubs`` / ``first_mapper_count`` /
        # ``levels[].xp``. The PUT-response snapshot in mapper.py uses the SAME
        # ``xp`` key so the two endpoints can never disagree.
        # Level titles are lazy msgids, so str() them HERE: the ladder is a
        # module-level table imported once, while the language is per request.
        return {
            "xp": xp,
            "level": progress["level"],
            "title": str(progress["title"]),
            "xp_into_level": progress["xp_into_level"],
            "xp_for_next_level": progress["xp_for_next_level"],
            "distinct_mapped_pubs": stats["mapped_pubs_count"],
            "amenity_votes_count": stats["amenity_votes_count"],
            "first_mapper_count": stats["first_mapper_count"],
            "completed_pubs_count": stats["completed_pubs_count"],
            "levels": [
                {"level": lvl["level"], "title": str(lvl["title"]), "xp": lvl["xp"]}
                for lvl in maper_levels()
            ],
            "xp_rules": maper_xp_rules(),
        }

    def get_pivar(self, obj: Account) -> dict:
        """Additive Pivař ladder, parallel to the Mapér account block."""
        xp = self._stats_for(obj)["pivar_xp"]
        progress = pivar_progress(xp)
        return {
            "xp": xp,
            "level": progress["level"],
            "title": str(progress["title"]),
            "xp_into_level": progress["xp_into_level"],
            "xp_for_next_level": progress["xp_for_next_level"],
            "levels": [
                {"level": lvl["level"], "title": str(lvl["title"]), "xp": lvl["xp"]}
                for lvl in pivar_levels()
            ],
            "xp_rules": pivar_xp_rules(),
        }

    def get_ugc_consent(self, obj: Account) -> dict:
        return ugc_consent_snapshot(obj)


class AccountUpdateSerializer(serializers.ModelSerializer):
    """Writable account subset accepted by PATCH /v1/account/me.

    ``nickname`` is
    validated by the single source of truth (:func:`accounts.validate_nickname`);
    an empty string is coerced to NULL (clearing the handle frees it). The DB
    UniqueConstraint is the race backstop — a concurrent claim surfaces as an
    ``IntegrityError`` on save, mapped to 409 ``nickname_taken``.
    """

    # Allow null + blank so the client can CLEAR the handle. ModelSerializer would
    # otherwise reject "" because the model field rejects blank on a CharField with
    # null=True; we coerce ""→None in validate_nickname.
    #
    # NO ``max_length`` here: DRF runs a field-level max_length check BEFORE
    # validate_nickname, and it raises with the built-in code 'max_length' (not our
    # contract code). The single source of truth (accounts.validate_nickname) owns
    # the 20-char ceiling and emits code='nickname_too_long' in the {detail, code}
    # shape the mobile client branches on.
    nickname = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    max_distance_km = serializers.FloatField(
        required=False,
        allow_null=True,
        min_value=0.1,
        max_value=100.0,
    )

    class Meta:
        model = Account
        fields = [
            "nickname",
            "display_name",
            "is_public",
            "hide_pub_names",
            "compass_mode",
            "max_distance_km",
            "price_currency",
            "haptic_enabled",
            "sound_enabled",
            "hide_closed_pubs",
            "marketing_emails_enabled",
            "share_default",
            "night_autopublish",
            "show_as_pub_regular",
        ]

    def validate_nickname(self, value: str | None) -> str | None:
        # Coerce empty → None (clear). Otherwise run the canonical validator,
        # which raises AccountError; re-raise as a DRF ValidationError carrying the
        # stable code so the view can map it to {detail, code}.
        if value is None or not value.strip():
            return None
        try:
            return accounts.validate_nickname(value, account=self.instance)
        except AccountError as exc:
            raise serializers.ValidationError(exc.message, code=exc.code) from exc


# ---------------------------------------------------------------------------
# Release-note ("what's new") serializers
# ---------------------------------------------------------------------------


class ReleaseNoteItemSerializer(serializers.Serializer):
    """A single highlight bullet in the response body.

    ``text_en`` is additive and may be empty: older notes were written before
    the app spoke English, and the client hides the popup rather than showing
    Czech to an English user.
    """

    icon = serializers.CharField(allow_blank=True)
    text = serializers.CharField()
    text_en = serializers.CharField(allow_blank=True)


class ReleaseNoteSerializer(serializers.ModelSerializer):
    """Response body for GET /v1/release-notes.

    ``items`` reads the related ReleaseNoteItem rows in their ``order`` (the
    related manager honours ReleaseNoteItem.Meta.ordering). ``title_en`` is
    additive and blank on notes that have no English copy."""

    items = ReleaseNoteItemSerializer(many=True, read_only=True)

    class Meta:
        model = ReleaseNote
        fields = ["version", "title", "title_en", "items"]
        read_only_fields = fields


# ---------------------------------------------------------------------------
# Pub amenities ("Zmapuj hospodu")
# ---------------------------------------------------------------------------


class PubAmenityVoteRequestSerializer(serializers.Serializer):
    """One row of the PUT /v1/pub-amenities/votes {"votes": [...]} array.

    ``lat``/``lng`` are bounds-checked but ``cache_key`` is NEVER accepted from
    the client — it is always derived server-side via geohash8(lat, lng). There
    is deliberately NO validation that ``value`` or ``amenity_key`` is a known
    active kind, so a stale-or-newer client can never get a 4xx and break its
    offline queue (the active-kind check is done in the VIEW: ignore, not 400).
    A ``value`` of null is an explicit retraction. ``taxonomy_version`` is
    analytics-only and never gates the write.
    """

    # name is REQUIRED and non-blank: it is the geohash-8 collision guard
    # (§2.6/§4.2 "name is always sent"). A blank name would create a guardless
    # aggregate whose votes then leak to any business sharing the ~38m cell, so
    # reject it here rather than store "". (Unlike value/amenity_key, name is NOT
    # part of the forward-compat "never 4xx" contract — only unknown KEYS are.)
    name = serializers.CharField(max_length=255)
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lng = serializers.FloatField(min_value=-180, max_value=180)
    city = serializers.CharField(
        max_length=128, required=False, allow_null=True, allow_blank=True, default=""
    )
    external_id = serializers.CharField(
        max_length=128, required=False, allow_null=True, allow_blank=True, default=""
    )
    amenity_key = serializers.SlugField(max_length=40)  # active-kind check in the VIEW (ignore-not-400)
    value = serializers.ChoiceField(
        choices=PubAmenityVote.Value.choices, required=True, allow_null=True
    )  # null => retract
    client_updated_at = serializers.DateTimeField()  # wire field; the per-amenity LWW key
    taxonomy_version = serializers.IntegerField(
        required=False, allow_null=True, min_value=1
    )  # analytics-only; stored, never validated


class PubAmenityVotesRequestSerializer(serializers.Serializer):
    """Top-level {"votes": [...]} wrapper for PUT /v1/pub-amenities/votes."""

    votes = PubAmenityVoteRequestSerializer(many=True, min_length=1)

    def validate_votes(self, value: list) -> list:
        if len(value) > 50:
            raise serializers.ValidationError("At most 50 amenity votes may be sent at once.")
        return value


class PubAmenityKindSerializer(serializers.Serializer):
    """Output-only — emits the canonical wire field names for one AmenityKind.

    The model keeps the columns named label/short_label/filter_candidate/rank/
    active; the wire contract (and the mobile WireAmenityKind type) uses
    label_cs/short_label_cs/map_filterable/is_active/order.

    ``label``/``short_label`` are additive and already resolved for the
    requesting language, so a new client can render them without knowing which
    language it asked for. The ``_cs`` pair stays byte-identical for released
    app versions.
    """

    key = serializers.CharField()
    group = serializers.CharField()
    label_cs = serializers.CharField(source="label")
    short_label_cs = serializers.CharField(source="short_label")
    label_en = serializers.SerializerMethodField()
    short_label_en = serializers.SerializerMethodField()
    label = serializers.SerializerMethodField()
    short_label = serializers.SerializerMethodField()
    icon = serializers.CharField()
    map_filterable = serializers.BooleanField(source="filter_candidate")
    is_active = serializers.BooleanField(source="active")
    order = serializers.IntegerField(source="rank")

    def get_label_en(self, obj) -> str:
        return obj.label_en or obj.label

    def get_short_label_en(self, obj) -> str:
        return obj.short_label_en or obj.short_label

    def get_label(self, obj) -> str:
        return self.get_label_en(obj) if current_locale() == "en" else obj.label

    def get_short_label(self, obj) -> str:
        return self.get_short_label_en(obj) if current_locale() == "en" else obj.short_label


class PubAmenityReadQuerySerializer(serializers.Serializer):
    """Query params for GET /v1/pub-amenities (public aggregate read)."""

    cache_keys = serializers.CharField()  # comma-split + cap to AMENITY_READ_MAX_KEYS in the view
    name = serializers.CharField(required=False, allow_blank=True, default="")  # names_match guard


def _amenity_vote_item(vote: PubAmenityVote) -> dict:
    """Serialize one PubAmenityVote for GET /v1/pub-amenities/votes (restore).

    Carries the LWW key (client_updated_at) for cross-device restore. Lat/lng
    stay omitted; name + pub_identity_key let clients keep neighbouring pubs in
    the same geohash cell separated.
    """
    return {
        "cache_key": vote.cache_key,
        "pub_identity_key": vote.pub_identity_key,
        "name": vote.name,
        "amenity_key": vote.amenity_key,
        "value": vote.value,
        "client_updated_at": vote.client_updated_at.isoformat(),
    }


def _amenity_aggregate_item(agg, my_value=None) -> dict:
    """Serialize one PubAmenity aggregate to the <Aggregate> wire shape.

    ``my_value`` is the authenticated caller's own vote ("yes"|"no"|None),
    populated ONLY when the request is authenticated; None for anonymous reads.
    lat/lng/name are NEVER emitted (privacy, §6). ``confidence`` is rounded to 2
    on the wire.
    """
    return {
        "amenity_key": agg.amenity_key,
        "yes_count": agg.yes_count,
        "no_count": agg.no_count,
        "distinct_voter_count": agg.distinct_voter_count,
        "status": agg.status,
        "confidence": round(agg.confidence, 2),
        "my_value": my_value,
    }
