"""
pubs.api.views — DRF views for the pub-hours API.

Endpoints
---------
POST   /v1/pub-hours   → PubHoursView
POST   /v1/pubs        → UserAddedPubView
POST   /v1/pub-reports → PubReportView
GET    /v1/pub-reports/blocked → BlockedPubReportsView
GET/POST /v1/pubs/suggest → PubLocationSuggestView
GET/POST /v1/pubs/geocode → PubLocationGeocodeView
POST   /v1/pubs/reverse-geocode → PubLocationReverseGeocodeView
GET    /v1/beer-brands/suggest → BeerBrandSuggestView
POST   /v1/drinks      → DrinksView
PATCH  /v1/drinks/<client_id> → DrinksView
DELETE /v1/drinks/<client_id> → DrinksView
GET    /v1/release-notes → ReleaseNotesView
GET    /v1/health      → HealthView
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import math
import re
import secrets
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.cache import cache as default_cache
from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from django.db import (
    IntegrityError,
    OperationalError,
    close_old_connections,
    connection,
    transaction,
)
from django.db.models import (
    Avg,
    Case,
    Count,
    DateField,
    DateTimeField,
    Exists,
    ExpressionWrapper,
    F,
    FloatField,
    Func,
    IntegerField,
    Max,
    Min,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    Sum,
    TextField,
    Value,
    When,
    prefetch_related_objects,
)
from django.db.models.functions import (
    ACos,
    Cast,
    Coalesce,
    Concat,
    Cos,
    ExtractHour,
    Greatest,
    Least,
    Lower,
    NullIf,
    Radians,
    Sin,
    TruncDate,
    TruncMonth,
)
from django.db.models.lookups import LessThan
from django.utils import timezone as dj_timezone
from django.utils.translation import gettext, gettext_lazy
from rest_framework import status
from rest_framework.exceptions import APIException, AuthenticationFailed
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from pubs import accounts, emailer
from pubs.account_export_jobs import (
    claim_account_export_job,
    mark_account_export_delivered,
    retry_account_export,
)
from pubs.accounts import AccountError
from pubs.api.drink_validation import drink_validation_errors
from pubs.api.throttling import SharedScopedRateThrottle as ScopedRateThrottle
from pubs.beer_catalog import (
    ALLOWED_BEER_VOLUMES_ML,
    BeerCatalogMatchCache,
    BeerSuggestion,
    beer_menu_identity,
    dedupe_beer_menu,
    match_beer,
    match_beer_identity,
    normalize_beer_text,
    suggest_beers,
    sync_pub_beer_indexes_for_menu,
    upsert_pub_beer_brand,
)
from pubs.beer_photo_deletions import (
    enqueue_beer_photo_file_deletion,
    retry_beer_photo_file_deletions,
    schedule_beer_photo_file_deletions,
)
from pubs.beer_photo_gallery import BEER_PHOTO_SHARED_VISIBILITIES, beer_photo_key
from pubs.beer_ranking import classify_styles
from pubs.beer_watch import pub_product_ids, record_new_tap_events
from pubs.community_trust import trusted_account_q
from pubs.discovery import PLACE_RESTAURANT, place_kind_for
from pubs.enrichment import (
    GoogleGeocodingSource,
    GoogleGeocodingUnavailableError,
    GooglePlacesAutocompleteSource,
    GooglePlacesUnavailableError,
    OpenRouterDailyCapExceededError,
    OpenRouterUnavailableError,
    community_hours_to_osm,
    geohash6,
    geohash8,
    names_match,
)
from pubs.enrichment.coverage import coverage_country
from pubs.external_api_budget import reserve_external_api_request
from pubs.feedback_attachments import (
    FeedbackAttachmentError,
    process_feedback_attachment,
)
from pubs.i18n import (
    LocalizedText,
    current_locale,
    locale_for_account,
    normalize_locale,
    remember_account_locale,
    render_localized,
)
from pubs.identity import (
    matching_pub_row,
    normalize_pub_name,
    resolve_pub_identities,
    resolve_pub_identity,
)
from pubs.identity import pub_identity_key as _pub_identity_key
from pubs.mapper import maper_snapshot
from pubs.menu_scan import (
    MenuScanError,
    extract_drinks_from_image,
    validate_and_prepare_image,
)
from pubs.models import (
    BEER_CHECKIN_TAGS,
    Account,
    AccountDeletionOperation,
    AccountExportJob,
    AccountIdentityAlias,
    AccountMappedPub,
    AccountPubCompletion,
    AccountUsageStats,
    AmenityKind,
    AmenityXpLedger,
    AuthToken,
    BeerBrand,
    BeerCheckIn,
    BeerCheckInReaction,
    BeerPhoto,
    BeerPhotoDeletionTombstone,
    BeerPhotoFileDeletion,
    BeerRanking,
    BeerTapEvent,
    BeerWatch,
    BeerWatchPush,
    ClientEvent,
    CommunityEvent,
    CommunityEventMembership,
    CommunityEventTeam,
    CommunityEventTeamMembership,
    ContentReport,
    DrinkLog,
    EmailCredential,
    FeedbackReport,
    Follow,
    FriendActivityChatState,
    FriendActivityMessage,
    FriendActivityReaction,
    FriendActivityResponse,
    FriendBlock,
    FriendHomeCheckin,
    FriendInviteCode,
    FriendNotification,
    FriendPubActivity,
    FriendPubActivityRecipient,
    Friendship,
    NightRound,
    OfflineMutationTombstone,
    PartyEvening,
    PartyEveningDrink,
    PartyEveningMember,
    PartyGame,
    PartyGameAlias,
    PartyGameEvent,
    PhotoContest,
    PhotoContestEntry,
    PhotoContestVote,
    PubAlias,
    PubAmenity,
    PubAmenityVote,
    PubAmenityVoteTombstone,
    PubBeerBrand,
    PubBeerProduct,
    PubCommunityData,
    PubCommunityXpLedger,
    PubContributionLog,
    PubDirectory,
    PubEvent,
    PubExternalBeerMenu,
    PubFavorite,
    PubFavoriteTombstone,
    PubGooglePlace,
    PubHours,
    PublishedNight,
    PublishedNightComment,
    PublishedNightPubReference,
    PubNameCorrection,
    PubPriceIndex,
    PubRating,
    PubRatingTombstone,
    PubReport,
    PubSearchCache,
    PubVisit,
    PubVisitedMark,
    PubVisitedMarkTombstone,
    PubVisitReaction,
    PushDevice,
    ReleaseNote,
    TourInvite,
    TourPlan,
    TourRunMember,
    UserAddedPub,
    XpEvent,
    account_deletion_fingerprint,
    account_deletion_fingerprint_matches,
    beer_photo_thumbnail_name,
    hash_account_token,
)
from pubs.photo_contest import _rank_xp, current_photo_contest
from pubs.photos import BeerPhotoError, process_beer_photo, store_beer_photo_thumbnail
from pubs.pivar import pivar_snapshot
from pubs.price_index import upsert_pub_price_index
from pubs.user_added_pub_geocoding import resolve_user_added_pub_location
from pubs.xp_events import record_xp_event

from . import piva_views
from .authentication import AccountTokenAuthentication, WebSessionAuthentication
from .cache import get_cached_pub_details, get_or_enrich
from .client_time import bounded_client_time
from .drink_flags import evaluate_drink_flags
from .profile_helpers import (
    derive_account_public_achievements,
    derive_account_public_badge_progress,
    derive_account_public_stats,
)
from .serializers import (
    DRINK_PUB_MOVE_FIELDS,
    AccountDeletionOperationSerializer,
    AccountMeSerializer,
    AccountRegisterSerializer,
    AccountSerializer,
    AccountUpdateSerializer,
    BeerBrandSuggestionSerializer,
    BeerBrandSuggestQuerySerializer,
    BeerCheckInReactionSerializer,
    BeerCheckInRequestSerializer,
    BeerCheckInSerializer,
    BeerPhotoSerializer,
    BeerPhotoUploadSerializer,
    BlockedPubsResponseSerializer,
    ClientEventRequestSerializer,
    ContentReportRequestSerializer,
    ContentReportSerializer,
    DrinkRequestSerializer,
    DrinkUpdateSerializer,
    FeedbackReportSerializer,
    FeedbackRequestSerializer,
    FriendActivityReactionSerializer,
    FriendActivityRequestSerializer,
    FriendActivityResponseSerializer,
    FriendBlockRequestSerializer,
    FriendDrinkFeedQuerySerializer,
    FriendInviteSerializer,
    FriendNotificationReadSerializer,
    FriendNotificationSerializer,
    FriendProfileSerializer,
    FriendPubActivitySerializer,
    FriendRequestCreateSerializer,
    FriendsBeerPhotoFeedSerializer,
    FriendSearchQuerySerializer,
    FriendSettingsPatchSerializer,
    FriendshipSerializer,
    LeaderboardQuerySerializer,
    MenuScanResultSerializer,
    PhotoContestEnterSerializer,
    PhotoContestEntrySerializer,
    PhotoContestSerializer,
    PhotoContestVoteSerializer,
    PhotoContestWinnerSerializer,
    PubAmenityKindSerializer,
    PubAmenityReadQuerySerializer,
    PubAmenityVotesRequestSerializer,
    PubCommunityRequestSerializer,
    PubCommunityResponseSerializer,
    PubFavoriteRequestSerializer,
    PubHoursRequestSerializer,
    PubHoursResponseSerializer,
    PubInputSerializer,
    PublishedNightCommentRequestSerializer,
    PublishedNightCommentSerializer,
    PublishedNightFeedQuerySerializer,
    PublishedNightRequestSerializer,
    PublishedNightSerializer,
    PubLocationLookupQuerySerializer,
    PubLocationReverseGeocodeSerializer,
    PubNameCorrectionRequestSerializer,
    PubNameCorrectionSerializer,
    PubRatingRequestSerializer,
    PubReportBlockedQuerySerializer,
    PubReportRequestSerializer,
    PubReportSerializer,
    PubsNearQuerySerializer,
    PubVisitDeleteRequestSerializer,
    PubVisitedMarkRequestSerializer,
    PubVisitRequestSerializer,
    PushDeviceDeleteSerializer,
    PushDeviceRequestSerializer,
    PushDeviceResponseSerializer,
    RatedBeerSerializer,
    ReleaseNoteSerializer,
    RestorePurchasesRequestSerializer,
    UGCConsentRequestSerializer,
    UserAddedPubRenameRequestSerializer,
    UserAddedPubRequestSerializer,
    UserAddedPubSerializer,
    _amenity_aggregate_item,
    _amenity_vote_item,
    normalize_beer_checkin_tags,
    shot_volume,
)
from .stats import ALL_TOP_PUBS_LIMIT, compute_my_stats, drinking_day, drinking_day_bounds
from .ugc_consent import ugc_consent_precondition, ugc_consent_snapshot, ugc_may_publish
from .wrapped import WRAPPED_YEAR, compute_wrapped

logger = logging.getLogger(__name__)


def _optional_snapshot_page(request: Request, queryset, *, max_limit: int = 500):
    """Keep released snapshots complete; bound only explicit cursor reads."""
    raw_limit = request.query_params.get("limit")
    raw_cursor = request.query_params.get("cursor")
    if raw_limit is None and raw_cursor is None:
        return list(queryset), {}
    try:
        limit = int(raw_limit or "100")
        cursor = int(raw_cursor) if raw_cursor else None
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid pagination") from exc
    if not 1 <= limit <= max_limit or (cursor is not None and cursor < 1):
        raise ValueError("invalid pagination")
    page = queryset.order_by("-id")
    if cursor is not None:
        page = page.filter(id__lt=cursor)
    rows = list(page[: limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]
    return rows, {
        "next_cursor": str(rows[-1].id) if has_more and rows else None,
        "truncated": has_more,
    }


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# A write saved just before a read can commit after it. Rows changed this long
# before the caller's token are sent again, so such a row is never skipped.
DIARY_CHANGES_OVERLAP = timedelta(minutes=10)


def _diary_changes_since(request: Request) -> tuple[bool, datetime | None]:
    """Read ``?since=``: whether the caller syncs changes, and from when.

    No parameter keeps the released full snapshot. An empty, unreadable or
    future token answers with everything, so a client always recovers.
    """
    raw = request.query_params.get("since")
    if raw is None:
        return False, None
    if not re.fullmatch(r"[0-9]{1,18}", raw):
        return True, None
    since = timedelta(microseconds=int(raw))
    if since > dj_timezone.now() - _EPOCH:
        return True, None
    return True, _EPOCH + since - DIARY_CHANGES_OVERLAP


def _diary_changes_envelope(
    key: str,
    items: list[dict],
    *,
    started: datetime,
    full: bool,
    live_ids: list[uuid.UUID],
    removed: list[str],
) -> dict:
    """Changed rows plus what the client needs to check its copy is complete."""
    ids_hash = sum(client_id.int >> 96 for client_id in live_ids) % 2**32
    return {
        key: items,
        "removed": removed,
        "full": full,
        "next_since": str((started - _EPOCH) // timedelta(microseconds=1)),
        "total": len(live_ids),
        "ids_hash": f"{ids_hash:08x}",
    }


def _diary_removed_since(
    account: Account,
    resource: str,
    since: datetime,
    live_ids: list[uuid.UUID],
) -> list[str]:
    """Deleted IDs since ``since``; a visit added again after its deletion is live."""
    live = set(live_ids)
    return [
        str(client_id)
        for client_id in OfflineMutationTombstone.objects.filter(
            account=account,
            resource=resource,
            deleted_at__gt=since,
        ).values_list("client_id", flat=True)
        if client_id not in live
    ]


auth_logger = logging.getLogger("pubs.api.auth")

DEFAULT_BLOCKED_REPORT_RADIUS_KM = 25.0
_BEER_KEY_RE = re.compile(r"\s+")

# Radius buckets (km) retained for reading legacy nearby-search seed rows.
# radius_bucket = the smallest bucket >= the requested radius (capped at the
# largest), preserving the response shape for released clients.
PUBS_NEAR_RADIUS_BUCKETS = (5, 15, 50, 100)


def _internal_error() -> Response:
    """Opaque 500 — the body is identical across every endpoint."""
    return Response(
        {"detail": "Internal server error."},
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


_DEADLOCK_RETRY_ATTEMPTS = 3


def _atomic_with_deadlock_retry(write):
    """Run ``write`` in its own transaction; rerun it after a PostgreSQL deadlock.

    PostgreSQL rolls the victim's whole transaction back, so rerunning ``write``
    from its first read cannot double a row or an XP award. The error can also
    surface at COMMIT, where Django's deferred FK checks take their locks, so the
    retry wraps the atomic block rather than a single statement. Nested inside a
    caller's transaction the outer locks survive the rollback, so it never retries.
    """
    attempt = 1
    while True:
        try:
            with transaction.atomic():
                return write()
        except OperationalError as exc:
            if (
                attempt >= _DEADLOCK_RETRY_ATTEMPTS
                or connection.in_atomic_block
                or not accounts.is_row_lock_conflict(exc)
            ):
                raise
            attempt += 1
            logger.warning(
                "db: lock conflict %s, rerunning transaction (attempt %d of %d)",
                getattr(exc.__cause__, "sqlstate", ""),
                attempt,
                _DEADLOCK_RETRY_ATTEMPTS,
            )


def _log_account_bootstrap_failure(reason: str, *, device_id_already_existed: bool) -> None:
    auth_logger.warning(
        "account bootstrap rejected",
        extra={
            "event": "account_bootstrap_failure",
            "observability": {
                "reason": reason,
                "device_id_already_existed": device_id_already_existed,
            },
        },
    )


def _upsert_price_index_from_row(
    row,
    *,
    observed_at,
    source: str,
) -> PubPriceIndex | None:
    return upsert_pub_price_index(
        cache_key=row.cache_key,
        name=row.name,
        lat=row.lat,
        lng=row.lng,
        city=row.city or "",
        external_id=row.external_id or "",
        beers=row.beers,
        observed_at=observed_at,
        source=source,
    )


def _coded_error(exc) -> Response:
    """Map a domain error (AccountError / MenuScanError …) to its Response."""
    return Response({"detail": exc.message, "code": exc.code}, status=exc.http_status)


def _idempotent_delete(queryset, *, scope: str, key_label: str) -> Response:
    """Delete account-scoped rows → {"deleted": <bool>}.

    A foreign / missing / already-deleted key matches nothing → deleted: false,
    never a hard 404, so the client's offline delete queue can retry safely.
    """
    try:
        deleted_count, _ = queryset.delete()
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "%s: unexpected error deleting offline %s (%s)",
            scope,
            key_label,
            type(exc).__name__,
        )
        return _internal_error()
    return Response({"deleted": deleted_count > 0}, status=status.HTTP_200_OK)


def _idempotent_delete_with_tombstone(
    queryset,
    *,
    account: Account,
    resource: str,
    scope: str,
    key_label: str,
    key_value,
) -> Response:
    """Atomically delete a private offline fact and retain its remove-wins UUID.

    Locking the account row matches DrinksView's POST serialization and gives
    PubVisit POST the same race-free boundary: either POST wins before DELETE,
    or DELETE's tombstone makes the later POST a successful no-op.
    """
    try:
        with transaction.atomic():
            locked_account = Account.objects.select_for_update().filter(
                pk=account.pk, status=Account.Status.ACTIVE
            ).first()
            if locked_account is None:
                return Response(
                    {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                    status=status.HTTP_409_CONFLICT,
                )
            deleted_count, _ = queryset.delete()
            OfflineMutationTombstone.objects.get_or_create(
                account=locked_account,
                resource=resource,
                client_id=key_value,
            )
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "%s: unexpected error deleting offline %s (%s)",
            scope,
            key_label,
            type(exc).__name__,
        )
        return _internal_error()
    return Response({"deleted": deleted_count > 0}, status=status.HTTP_200_OK)


def _radius_bucket(radius_km: float) -> int:
    """Smallest bucket >= radius_km (capped at the largest bucket)."""
    for bucket in PUBS_NEAR_RADIUS_BUCKETS:
        if radius_km <= bucket:
            return bucket
    return PUBS_NEAR_RADIUS_BUCKETS[-1]


def _haversine_km(a_lat: float, a_lng: float, b_lat: float, b_lng: float) -> float:
    radius_km = 6371.0
    d_lat = math.radians(b_lat - a_lat)
    d_lng = math.radians(b_lng - a_lng)
    lat1 = math.radians(a_lat)
    lat2 = math.radians(b_lat)
    h = math.sin(d_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(d_lng / 2) ** 2
    return 2 * radius_km * math.asin(math.sqrt(h))


def _beer_identity_key(value: str) -> str:
    normalized = _BEER_KEY_RE.sub(" ", (value or "").strip().casefold())
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _beer_identity_filters(beer_key: str, brewery_key: str) -> dict[str, str]:
    filters = {"beer_key": beer_key}
    if brewery_key:
        filters["brewery_key"] = brewery_key
    return filters


def _beer_identity_query(
    beer_name: str,
    brewery_name: str,
    *,
    exact_brewery: bool = False,
    match_cache: BeerCatalogMatchCache | None = None,
) -> Q:
    """Canonical product identity plus the legacy text-hash fallback."""

    legacy_beer_key = _beer_identity_key(beer_name)
    legacy_brewery_key = _beer_identity_key(brewery_name)
    legacy = (
        Q(beer_key=legacy_beer_key, brewery_key=legacy_brewery_key)
        if exact_brewery
        else Q(**_beer_identity_filters(legacy_beer_key, legacy_brewery_key))
    )
    match = match_beer_identity(beer_name, brewery_name, match_cache=match_cache)
    if match is None or match.product is None:
        return legacy
    canonical = Q(beer_key=match.product.key)
    if exact_brewery:
        canonical &= Q(brewery_key=match.brand.key if brewery_name.strip() else "")
    elif brewery_name.strip():
        canonical &= Q(brewery_key=match.brand.key)
    return canonical | legacy


def _beer_tag_counts(tag_values) -> dict[str, int]:
    counts = {tag: 0 for tag in BEER_CHECKIN_TAGS}
    for tags in tag_values:
        for tag in normalize_beer_checkin_tags(tags):
            counts[tag] += 1
    return {tag: count for tag, count in counts.items() if count}


def _beer_top_tags(tag_counts: dict[str, int]) -> list[str]:
    return sorted(tag_counts, key=lambda tag: (-tag_counts[tag], BEER_CHECKIN_TAGS.index(tag)))[:3]


FRIEND_ACTIVITY_DEFAULT_TTL = timedelta(hours=4)
FRIEND_ACTIVITY_MAX_TTL = timedelta(hours=8)

# Quiet-hours and the party streak are evaluated against Czech local wall-clock,
# never UTC, so an 11pm push is muted regardless of the server timezone.
PRAGUE_TZ = ZoneInfo("Europe/Prague")

# Party leaderboard window: pub visits in the trailing 30 days.
LEADERBOARD_WINDOW = timedelta(days=30)
# The drinking day rolls at 04:00 local (see api/stats.py); shifting before
# TruncDate is how the existing leaderboard buckets nights, and the Souboj
# must bucket them identically or the two screens disagree.
_DRINKING_DAY_SHIFT = timedelta(hours=4)
GLOBAL_LEADERBOARD_CACHE_TTL = 300
GLOBAL_LEADERBOARD_CACHE_ROWS = 200
# Friend dashboard shared-evening stats stay recent enough to be useful while
# keeping the hot /v1/friends read path bounded as accounts build history.
FRIEND_SHARED_STATS_WINDOW = timedelta(days=365)


def _friend_display_name(account: Account | None) -> str:
    if account is None:
        return gettext_lazy("Kamarád")
    if account.nickname:
        return f"@{account.nickname}"
    if account.display_name:
        return account.display_name
    return gettext_lazy("Kamarád")


def _is_active_account(account: Account) -> bool:
    return account.status == Account.Status.ACTIVE


def _accepted_friend_ids(account: Account) -> list[int]:
    cached = getattr(account, "_accepted_friend_ids_cache", None)
    if cached is not None:
        return cached
    rows = Friendship.objects.filter(status=Friendship.Status.ACCEPTED).filter(
        Q(requester=account) | Q(recipient=account)
    )
    friend_ids: list[int] = []
    for row in rows.select_related("requester", "recipient").only(
        "requester_id",
        "recipient_id",
        "requester__status",
        "recipient__status",
    ):
        friend = row.recipient if row.requester_id == account.id else row.requester
        if _is_active_account(friend):
            friend_ids.append(friend.id)
    account._accepted_friend_ids_cache = friend_ids
    return friend_ids


def _shared_pub_stats(
    account: Account, friend_ids: list[int]
) -> tuple[dict[int, dict[str, object]], set]:
    """Return shared-evening stats plus the set of shared local dates.

    A shared evening is currently a same-day visit to the same geohash-8 pub,
    bucketed on the Europe/Prague local date so a late-night beer counts on the
    night it actually happened for CZ/SK users (never the UTC rollover). This
    avoids storing any route or raw GPS history and stays cheap enough for the
    friend dashboard; a future version can tighten it to true time overlap.

    Returns ``(stats, shared_dates)`` from a single pass over the same two
    PubVisit scans: ``stats`` is keyed by friend account id, and ``shared_dates``
    is the set of distinct local dates the party was out together — the raw
    material for the consecutive-week streak. Privacy-safe: only geohash + local
    date, never raw coordinates.
    """

    if not friend_ids:
        return {}, set()
    stats: dict[int, dict[str, object]] = {
        friend_id: {"shared_count": 0, "last_shared_at": None, "last_pub_name": ""}
        for friend_id in friend_ids
    }
    cutoff = dj_timezone.now() - FRIEND_SHARED_STATS_WINDOW
    my_visits = list(
        PubVisit.objects.filter(account=account, started_at__gte=cutoff).values_list(
            "cache_key", "started_at", "name"
        )
    )
    if not my_visits:
        return stats, set()

    def _local_date(value):
        return dj_timezone.localtime(value, PRAGUE_TZ).date()

    my_keys = {(cache_key, _local_date(started_at)) for cache_key, started_at, _ in my_visits}
    my_pub_names = {
        (cache_key, _local_date(started_at)): name for cache_key, started_at, name in my_visits
    }
    shared_dates: set = set()
    # Only friend visits to a pub I also visited can be shared, so the database
    # drops the rest instead of materializing a year of every friend's history.
    friend_visits = (
        PubVisit.objects.filter(
            account_id__in=friend_ids,
            started_at__gte=cutoff,
            cache_key__in={cache_key for cache_key, _, _ in my_visits},
        )
        .order_by("-started_at")
        .values_list("account_id", "cache_key", "started_at", "name")
    )
    seen_pairs: set[tuple[int, str, object]] = set()
    for account_id, cache_key, started_at, name in friend_visits:
        local_date = _local_date(started_at)
        key = (cache_key, local_date)
        if key not in my_keys:
            continue
        shared_dates.add(local_date)
        pair = (account_id, cache_key, local_date)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        item = stats[account_id]
        item["shared_count"] = int(item["shared_count"]) + 1
        last_shared_at = item["last_shared_at"]
        if last_shared_at is None or started_at > last_shared_at:
            item["last_shared_at"] = started_at
            item["last_pub_name"] = my_pub_names.get(key) or name
    return stats, shared_dates


def _friend_rituals(shared_count: int) -> list[dict[str, str]]:
    rituals: list[dict[str, str]] = []
    if shared_count >= 1:
        rituals.append({"key": "first_round", "title": gettext_lazy("První společné pivo")})
    if shared_count >= 3:
        rituals.append({"key": "regular_table", "title": gettext_lazy("Už máte svůj stůl")})
    if shared_count >= 10:
        rituals.append({"key": "house_crew", "title": gettext_lazy("Hospodská dvojka")})
    return rituals


def _friend_stats_item(stats: dict) -> dict:
    """One friend_stats entry from a per-account shared-stats dict (or {})."""
    shared_count = int(stats.get("shared_count") or 0)
    last_shared_at = stats.get("last_shared_at")
    return {
        "shared_pub_count": shared_count,
        "last_shared_at": last_shared_at.isoformat() if last_shared_at else None,
        "last_pub_name": stats.get("last_pub_name") or "",
        "rituals": _friend_rituals(shared_count),
    }


def _friend_profile_context(request: Request) -> dict:
    return {"request": request}


def _friend_activity_context(request: Request, blocked_ids: set[int] | None = None) -> dict:
    """Serializer context for FriendPubActivitySerializer.

    Carries ``request`` (avatar URLs), ``account`` so the serializer can resolve
    ``my_response`` for the caller, and ``blocked_ids`` so a blocked account never
    surfaces in the GOING roster the caller sees (bidirectional, mirroring the
    other block-gated read paths). Callers that already built the block set pass
    it in to avoid a duplicate query.
    """
    if blocked_ids is None:
        blocked_ids = _blocked_account_ids(request.user)
    return {"request": request, "account": request.user, "blocked_ids": blocked_ids}


def _friend_activity_prefetches() -> tuple[Prefetch, str]:
    """The RSVP + reaction prefetches every FriendPubActivity read path needs."""
    return (
        Prefetch(
            "responses",
            queryset=FriendActivityResponse.objects.select_related("account"),
        ),
        "reactions",
    )


# Who besides the author may see a check-in: friends see both, public adds the beer page.
BEER_CHECKIN_SHARED_VISIBILITIES = piva_views.SHARED_VISIBILITIES


def _beer_checkin_context(request: Request) -> dict:
    return {"request": request, "account": request.user}


def _beer_checkin_queryset():
    return BeerCheckIn.objects.select_related("account", "beer_product__brand").prefetch_related(
        "reactions"
    )


def _published_night_context(request: Request) -> dict:
    return {
        "request": request,
        "account": request.user,
        "viewer_blocked_ids": _blocked_account_ids(request.user),
        "viewer_accepted_friend_ids": set(_accepted_friend_ids(request.user)),
    }


def _published_night_queryset(viewer: Account):
    """Night rows with viewer-specific reaction/comment state in one query."""

    viewer_round = NightRound.objects.filter(night_id=OuterRef("pk"), account=viewer)
    blocked_ids = _blocked_account_ids(viewer)
    round_counts = (
        NightRound.objects.filter(night_id=OuterRef("pk"))
        .values("night_id")
        .annotate(total=Count("id"))
        .values("total")
    )
    comment_counts = PublishedNightComment.objects.filter(
        night_id=OuterRef("pk"),
        is_removed=False,
        account__status=Account.Status.ACTIVE,
    )
    if blocked_ids:
        comment_counts = comment_counts.exclude(account_id__in=blocked_ids)
    comment_counts = comment_counts.values("night_id").annotate(total=Count("id")).values("total")
    return PublishedNight.objects.select_related("account").annotate(
        rounds_count=Coalesce(
            Subquery(round_counts, output_field=IntegerField()),
            Value(0),
        ),
        viewer_has_round=Exists(viewer_round),
        comments_count=Coalesce(
            Subquery(comment_counts, output_field=IntegerField()),
            Value(0),
        ),
    )


def _published_night_visible_to(night: PublishedNight, viewer: Account) -> bool:
    """Apply the union of the global and friends feed visibility rules."""

    if night.is_removed or night.account.status != Account.Status.ACTIVE:
        return False
    if night.account_id == viewer.pk:
        return True
    if night.account_id in _blocked_account_ids(viewer):
        return False

    # A public night is explicit item-level consent. Global discovery therefore
    # does not depend on profile visibility or ghost mode, but—like the global
    # leaderboard—it does require a nickname so the author has a usable identity.
    if night.visibility == PublishedNight.Visibility.PUBLIC and night.account.nickname:
        return True

    # The friends surface mirrors BeerCheckIn: accepted relationship and no
    # ghost mode. Both friends/public night visibility values are allowed there.
    return (
        not night.account.ghost_mode
        and night.account_id in _accepted_friend_ids(viewer)
        and night.visibility
        in (PublishedNight.Visibility.FRIENDS, PublishedNight.Visibility.PUBLIC)
    )


def _visible_published_night(viewer: Account, night_id) -> PublishedNight | None:
    night = (
        _published_night_queryset(viewer)
        .filter(
            public_id=night_id,
            account__status=Account.Status.ACTIVE,
            is_removed=False,
        )
        .first()
    )
    return night if night is not None and _published_night_visible_to(night, viewer) else None


def _party_membership_window(
    evening: PartyEvening,
    membership: PartyEveningMember,
) -> tuple[datetime, datetime]:
    """Return the exact interval in which one account belonged to a table."""

    started_at = (
        evening.started_at if membership.account_id == evening.host_id else membership.joined_at
    )
    end_candidates = [dj_timezone.now()]
    if evening.ended_at is not None:
        end_candidates.append(evening.ended_at)
    if membership.left_at is not None:
        end_candidates.append(membership.left_at)
    return started_at, min(end_candidates)


def _snapshot_party_evening(
    data: dict,
    account: Account,
) -> tuple[PartyEvening, PartyEveningMember] | None:
    """Validate transient party proof without ever persisting the join code."""

    code = (data.get("party_code") or "").strip().upper()
    if not code:
        return None
    membership = (
        PartyEveningMember.objects.select_related("evening")
        .filter(account=account)
        .filter(
            Q(evening__join_code=code)
            | Q(evening__codes__join_code=code)
        )
        .distinct()
        .first()
    )
    if membership is None:
        return None
    evening = membership.evening
    grace = timedelta(minutes=10)
    evening_end = evening.ended_at or dj_timezone.now()
    if evening.started_at > data["ended_at"] + grace:
        return None
    if evening_end < data["started_at"] - grace:
        return None
    membership_start, membership_end = _party_membership_window(evening, membership)
    if membership_start > data["ended_at"] + grace:
        return None
    if membership_end < data["started_at"] - grace:
        return None
    return evening, membership


def _published_night_story_updates(data: dict, account: Account) -> dict:
    """Return only author-owned or consent-filtered optional story fields.

    Omitted request fields stay omitted so a released client updating the same
    drinking day cannot erase a newer client's story. Invalid/stale references
    are silently dropped: publishing the counts is more important than a hero
    tile, and rejecting a stale party code would break offline retries.
    """

    updates = {
        field: data[field] for field in ("title", "roast_line", "roast_basis") if field in data
    }
    reference_fields = ("participant_ids", "photo_ids", "game_ids")
    if not any(field in data for field in reference_fields):
        return updates

    if "photo_ids" in data:
        # Photo references may be either the server public id or the upload's
        # idempotent client id. Keeping an unresolved client id lets a photo
        # captured offline become the hero after its upload eventually lands.
        # Serialization still resolves only this author's friends-visible rows.
        updates["photo_ids"] = [str(value) for value in data["photo_ids"]]
        updates["hide_photos"] = not updates["photo_ids"]

    snapshot = _snapshot_party_evening(data, account)
    if snapshot is None:
        for field in ("participant_ids", "game_ids"):
            if field in data:
                updates[field] = []
        return updates
    evening, author_membership = snapshot

    blocked_ids = _blocked_account_ids(account)
    friend_ids = set(_accepted_friend_ids(account)) - blocked_ids

    if "participant_ids" in data:
        requested = [str(value) for value in data["participant_ids"]]
        canonical_by_requested = {
            str(account.public_id): str(account.public_id)
            for account in Account.objects.filter(public_id__in=requested)
        }
        canonical_by_requested.update(
            {
                str(alias.public_id): str(alias.account.public_id)
                for alias in AccountIdentityAlias.objects.select_related("account").filter(
                    public_id__in=requested,
                    account__status=Account.Status.ACTIVE,
                )
            }
        )
        canonical_requested = list(
            dict.fromkeys(
                canonical_by_requested[value]
                for value in requested
                if value in canonical_by_requested
            )
        )
        author_start, author_end = _party_membership_window(evening, author_membership)
        memberships = (
            PartyEveningMember.objects.select_related("account")
            .filter(
                evening=evening,
                account__public_id__in=canonical_requested,
                account__status=Account.Status.ACTIVE,
                account__ghost_mode=False,
                account__share_drinks_with_parta=True,
                account_id__in=friend_ids,
            )
            .exclude(account=account)
        )
        allowed = {
            str(membership.account.public_id)
            for membership in memberships
            if (
                (participant_window := _party_membership_window(evening, membership))[0]
                <= author_end
                and author_start <= participant_window[1]
            )
        }
        updates["participant_ids"] = [
            value for value in canonical_requested if value in allowed
        ]

    if "game_ids" in data:
        requested = [str(value) for value in data["game_ids"]]
        # Only a game this author put down is theirs to publish. The response
        # exposes catalogue identity/name/scoring only, never events or scores.
        rows = PartyGame.objects.filter(
            public_id__in=requested,
            evening=evening,
            started_by=account,
        )
        canonical_by_requested = {str(row.public_id): str(row.public_id) for row in rows}
        canonical_by_requested.update(
            {
                str(alias.public_id): str(alias.game.public_id)
                for alias in PartyGameAlias.objects.select_related("game").filter(
                    public_id__in=requested,
                    game__evening=evening,
                    game__started_by=account,
                )
            }
        )
        updates["game_ids"] = list(
            dict.fromkeys(
                canonical_by_requested[value]
                for value in requested
                if value in canonical_by_requested
            )
        )

    return updates


def _blocked_account_ids(account: Account) -> set[int]:
    """Account ids I have blocked OR that have blocked me (bidirectional).

    Used to gate search / requests / respond / react / dashboard / fanout /
    invite-resolve so a block hides both parties from each other everywhere.
    """
    cached = getattr(account, "_blocked_account_ids_cache", None)
    if cached is not None:
        return cached
    rows = FriendBlock.objects.filter(Q(blocker=account) | Q(blocked=account)).values_list(
        "blocker_id", "blocked_id"
    )
    blocked: set[int] = set()
    for blocker_id, blocked_id in rows:
        blocked.add(blocked_id if blocker_id == account.id else blocker_id)
    account._blocked_account_ids_cache = blocked
    return blocked


def _requested_activity_recipient_ids(
    requested_public_ids: list[uuid.UUID] | None,
    *,
    friend_ids: list[int],
    blocked_ids: set[int],
) -> list[int]:
    """Return DB ids an activity should target, or all eligible friends.

    ``None`` means the client omitted the field, preserving legacy fanout to all
    accepted non-blocked friends. A provided list is intersected with that safe
    friend set so stale local partičky or malicious ids never widen visibility.
    """
    eligible = [fid for fid in friend_ids if fid not in blocked_ids]
    if requested_public_ids is None:
        return eligible
    if not requested_public_ids or not eligible:
        return []
    eligible_set = set(eligible)
    return list(
        Account.objects.filter(
            id__in=eligible_set,
            public_id__in=requested_public_ids,
            status=Account.Status.ACTIVE,
        ).values_list("id", flat=True)
    )


def _apply_friend_activity_visibility(queryset, viewer: Account):
    """Limit friend activities to rows visible to ``viewer``.

    Activities without explicit target rows are legacy public-to-friends rows.
    Activities with targets are visible only when ``viewer`` is one of them.
    The caller still applies friendship/block/ghost gates before this helper.
    """
    target_rows = FriendPubActivityRecipient.objects.filter(activity_id=OuterRef("pk"))
    target_to_viewer = target_rows.filter(account=viewer)
    return queryset.annotate(
        has_explicit_targets=Exists(target_rows),
        targets_viewer=Exists(target_to_viewer),
    ).filter(Q(has_explicit_targets=False) | Q(targets_viewer=True))


def _friend_activity_visible_to(activity: FriendPubActivity, viewer: Account) -> bool:
    """Whether ``viewer`` passes the explicit activity-target gate."""
    has_targets = FriendPubActivityRecipient.objects.filter(activity=activity).exists()
    if not has_targets:
        return True
    return FriendPubActivityRecipient.objects.filter(
        activity=activity,
        account=viewer,
    ).exists()


def _prague_today_bounds(now=None) -> tuple[datetime, datetime]:
    """[start, end) of the current Europe/Prague local day, as aware datetimes.

    Plans are bucketed on the local (Prague) date so "dnešní plán" means the same
    calendar day a CZ/SK user sees, never the UTC rollover.
    """
    now = now or dj_timezone.now()
    local_now = dj_timezone.localtime(now, PRAGUE_TZ)
    start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _account_in_quiet_hours(account: Account, now=None) -> bool:
    """Whether ``account`` is inside its local (Europe/Prague) quiet-hours window.

    Returns False when quiet hours are disabled. The window runs from
    ``quiet_hours_start`` (inclusive) to ``quiet_hours_end`` (exclusive) in local
    hours and may wrap midnight (e.g. 23..9 mutes 23,0,1,..,8). A degenerate
    start == end window is treated as never-quiet.
    """
    if not getattr(account, "quiet_hours_enabled", False):
        return False
    start = int(getattr(account, "quiet_hours_start", 23)) % 24
    end = int(getattr(account, "quiet_hours_end", 9)) % 24
    if start == end:
        return False
    now = now or dj_timezone.now()
    hour = dj_timezone.localtime(now, PRAGUE_TZ).hour
    if start < end:
        return start <= hour < end
    # Wrapping window: quiet from start..23 and 0..end-1.
    return hour >= start or hour < end


def _friend_settings_payload(account: Account) -> dict:
    """The social-settings dict shared by the dashboard and FriendSettingsView."""
    return {
        "ghost_mode": bool(account.ghost_mode),
        "share_drinks_with_parta": bool(account.share_drinks_with_parta),
        "share_spend_with_parta": bool(account.share_spend_with_parta),
        "quiet_hours_enabled": bool(account.quiet_hours_enabled),
        "quiet_hours_start": int(account.quiet_hours_start),
        "quiet_hours_end": int(account.quiet_hours_end),
    }


def _party_streak(shared_dates: set) -> dict:
    """Consecutive-week party streak from a set of shared-evening local dates.

    A week (ISO year, week, Europe/Prague) is "lit" when it holds >=1 shared
    evening. Counting starts at the current week and walks backwards: the streak
    stays standing if the current week is not yet lit but last week was. Returns
    ``{"current_weeks": int, "this_week_lit": bool}``.
    """
    if not shared_dates:
        return {"current_weeks": 0, "this_week_lit": False}

    lit_weeks = {(d.isocalendar().year, d.isocalendar().week) for d in shared_dates}
    today = dj_timezone.localtime(dj_timezone.now(), PRAGUE_TZ).date()
    iso = today.isocalendar()
    cursor_year, cursor_week = iso.year, iso.week
    this_week_lit = (cursor_year, cursor_week) in lit_weeks

    # Allow a not-yet-lit current week: start the walk at last week instead so a
    # streak earned through last week is still reported as standing.
    if not this_week_lit:
        cursor_year, cursor_week = _previous_iso_week(cursor_year, cursor_week)

    streak = 0
    while (cursor_year, cursor_week) in lit_weeks:
        streak += 1
        cursor_year, cursor_week = _previous_iso_week(cursor_year, cursor_week)
    return {"current_weeks": streak, "this_week_lit": this_week_lit}


def _previous_iso_week(year: int, week: int) -> tuple[int, int]:
    """The ISO (year, week) seven days before the Monday of (year, week)."""
    monday = date.fromisocalendar(year, week, 1)
    prev = monday - timedelta(days=7)
    iso = prev.isocalendar()
    return iso.year, iso.week


def _single_friend_shared(account: Account, friend: Account) -> tuple[list[dict], set]:
    """Shared evenings with ONE friend (cheap — used by the friend profile GET).

    Returns ``(shared_evenings, shared_dates)`` where ``shared_evenings`` is a
    list of ``{"pub_name", "cache_key", "at"}`` dicts (most recent first, deduped
    per (pub, local date)) and ``shared_dates`` feeds the pair streak. Same
    same-day-same-geohash definition as ``_shared_pub_stats`` but scoped to a
    single friend, so it stays bounded regardless of how many friends I have.
    Privacy-safe: only geohash + local date, never raw coordinates.
    """

    cutoff = dj_timezone.now() - FRIEND_SHARED_STATS_WINDOW

    def _local_date(value):
        return dj_timezone.localtime(value, PRAGUE_TZ).date()

    my_visits = list(
        PubVisit.objects.filter(account=account, started_at__gte=cutoff).only(
            "cache_key", "started_at", "name"
        )
    )
    if not my_visits:
        return [], set()
    my_by_key: dict[tuple[str, object], tuple[str, object]] = {}
    for visit in my_visits:
        my_by_key[(visit.cache_key, _local_date(visit.started_at))] = (
            visit.name,
            visit.started_at,
        )

    friend_visits = (
        PubVisit.objects.filter(account=friend, started_at__gte=cutoff)
        .only("cache_key", "started_at", "name")
        .order_by("-started_at")
    )
    shared_dates: set = set()
    shared_evenings: list[dict] = []
    seen: set[tuple[str, object]] = set()
    for visit in friend_visits:
        local_date = _local_date(visit.started_at)
        key = (visit.cache_key, local_date)
        if key not in my_by_key:
            continue
        shared_dates.add(local_date)
        if key in seen:
            continue
        seen.add(key)
        my_name, my_started_at = my_by_key[key]
        shared_evenings.append(
            {
                "pub_name": my_name or visit.name,
                "cache_key": visit.cache_key,
                "at": my_started_at,
            }
        )
    shared_evenings.sort(key=lambda item: item["at"], reverse=True)
    return shared_evenings, shared_dates


def _send_friend_push(
    account_ids: list[int], title, body, data: dict, *, app_version_prefix: str | None = None, category: str | None = None
) -> None:
    """Best-effort Expo push fanout.

    Push tokens are secrets. This helper never logs token values, request bodies
    or response payloads; the in-app FriendNotification row is the durable truth
    if Expo is down or the device has disabled pushes.

    ``title``/``body`` may be a plain string or a ``LocalizedText``; devices are
    grouped by their stored language and each group gets its own rendering, so a
    Czech and an English phone on the same account both read their own copy.
    """

    if not account_ids:
        return

    # Drop any recipient currently inside their local quiet-hours window. This
    # suppresses only the PUSH; the in-app FriendNotification row is created
    # separately and is unaffected. Computed once against the same `now`.
    now = dj_timezone.now()
    quiet_account_ids = {
        account.id
        for account in Account.objects.filter(id__in=account_ids).only(
            "id", "quiet_hours_enabled", "quiet_hours_start", "quiet_hours_end"
        )
        if _account_in_quiet_hours(account, now)
    }
    deliver_ids = [account_id for account_id in account_ids if account_id not in quiet_account_ids]
    if not deliver_ids:
        return

    devices = PushDevice.objects.filter(
        account_id__in=deliver_ids,
        enabled=True,
        permission_status=PushDevice.PermissionStatus.GRANTED,
        friend_push_enabled=True,
    )
    if app_version_prefix is not None:
        # Released clients register display labels such as "v2.0.0 (1)".
        devices = devices.filter(
            Q(app_version__startswith=app_version_prefix)
            | Q(app_version__startswith=f"v{app_version_prefix}")
        )

    tokens_by_locale: dict[str, list[str]] = {}
    for push_token, device_locale in devices.values_list("push_token", "locale"):
        tokens_by_locale.setdefault(normalize_locale(device_locale), []).append(push_token)
    if not tokens_by_locale:
        return

    for locale, tokens in tokens_by_locale.items():
        rendered_title = render_localized(title, locale)
        rendered_body = render_localized(body, locale)
        _post_expo(
            [
                {
                    "to": token,
                    "title": rendered_title,
                    "body": rendered_body,
                    "sound": "default",
                    "data": data,
                    **({"categoryId": category} if category else {}),
                }
                for token in tokens
            ]
        )


def _post_expo(messages: list[dict]) -> None:
    """POST Expo push messages, best effort, and retire tokens Expo calls unreachable.

    Every push leaves the server through this one function, so local E2E can
    replace it. Never logs token values, bodies or responses.
    """

    # Expo caps a single /push/send POST at 100 messages. Tickets come back in
    # the same order as the messages sent, so a per-token delivery result maps
    # back to its device.
    chunk_size = max(1, int(getattr(settings, "EXPO_PUSH_CHUNK_SIZE", 100)))
    dead_tokens: list[str] = []
    for start in range(0, len(messages), chunk_size):
        batch = messages[start : start + chunk_size]
        try:
            response = requests.post(
                "https://exp.host/--/api/v2/push/send",
                json=batch,
                timeout=3,
            )
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "push delivery failed",
                extra={
                    "event": "push_delivery_failed",
                    "observability": {
                        "token_count": len(batch),
                        "error": exc.__class__.__name__,
                    },
                },
            )
            continue
        # An uninstalled app reports DeviceNotRegistered; disabling that token
        # shrinks future fanout.
        try:
            tickets = response.json().get("data", [])
        except Exception:  # noqa: BLE001
            tickets = []
        for message, ticket in zip(batch, tickets):
            if (
                isinstance(ticket, dict)
                and ticket.get("status") == "error"
                and (ticket.get("details") or {}).get("error") == "DeviceNotRegistered"
            ):
                dead_tokens.append(message["to"])

    if dead_tokens:
        PushDevice.objects.filter(push_token__in=dead_tokens).update(
            enabled=False,
            permission_status=PushDevice.PermissionStatus.DENIED,
        )


# The app shows Jdu / Možná / Nemůžu under a push of this category; apps that never registered it ignore it.
INVITATION_PUSH_CATEGORY = "friend_invitation"

_friend_push_executor = ThreadPoolExecutor(
    max_workers=max(1, int(getattr(settings, "FRIEND_PUSH_WORKERS", 2))),
    thread_name_prefix="friend-push",
)


def _resolve_pub_input(data: dict):
    """Resolve a client-selected pub while keeping the submitted diary text."""
    cache_key = geohash8(data["lat"], data["lng"])
    return resolve_pub_identity(
        cache_key,
        data.get("name") or "",
        lat=data["lat"],
        lng=data["lng"],
        city=data.get("city") or "",
        external_id=data.get("external_id") or "",
    )


def _run_friend_push(account_ids: list[int], title, body, data: dict, **options) -> None:
    """Run push delivery outside the request thread with clean DB connections."""

    close_old_connections()
    try:
        _send_friend_push(account_ids, title, body, data, **options)
    finally:
        close_old_connections()


def _dispatch_friend_push(account_ids: list[int], title, body, data: dict, **options) -> None:
    """Queue best-effort push without holding the API response open for Expo."""

    if not getattr(settings, "FRIEND_PUSH_ASYNC", True):
        _send_friend_push(account_ids, title, body, data, **options)
        return
    try:
        _friend_push_executor.submit(_run_friend_push, list(account_ids), title, body, dict(data), **options)
    except RuntimeError:
        logger.warning(
            "friend push dispatch unavailable",
            extra={"event": "friend_push_dispatch_unavailable"},
        )


def _create_friend_notification(
    *,
    recipient: Account,
    actor: Account,
    kind: str,
    title,
    body,
    friendship: Friendship | None = None,
    activity: FriendPubActivity | None = None,
    pub_cache_key: str = "",
    pub_name: str = "",
) -> FriendNotification:
    # The inbox row is stored already rendered, so it is written once in the
    # recipient's language rather than the sender's. Truncate after rendering:
    # a translation is free to be longer than the Czech source and the columns
    # are varchar(120)/varchar(240).
    locale = locale_for_account(recipient)
    return FriendNotification.objects.create(
        recipient=recipient,
        actor=actor,
        kind=kind,
        title=render_localized(title, locale)[:120],
        body=render_localized(body, locale)[:240],
        friendship=friendship,
        activity=activity,
        pub_cache_key=pub_cache_key,
        pub_name=pub_name,
    )


def _bulk_create_friend_notifications(
    *,
    recipient_ids: list[int],
    actor: Account,
    kind: str,
    title,
    body,
    activity: FriendPubActivity | None = None,
    pub_cache_key: str = "",
    pub_name: str = "",
) -> None:
    """Fan a single in-app notification out to many recipients in one INSERT.

    Replaces the per-recipient create loop so a broadcast to a large parta is one
    ``bulk_create`` instead of N queries. The push fan-out is separate.

    Each row is rendered in its own recipient's language; the text is resolved
    once per language, not once per recipient.
    """
    if not recipient_ids:
        return
    locales = dict(
        Account.objects.filter(id__in=recipient_ids).values_list("id", "locale")
    )
    rendered: dict[str, tuple[str, str]] = {}
    for locale in {normalize_locale(locales.get(rid, "")) for rid in recipient_ids}:
        rendered[locale] = (
            render_localized(title, locale)[:120],
            render_localized(body, locale)[:240],
        )
    FriendNotification.objects.bulk_create(
        [
            FriendNotification(
                recipient_id=recipient_id,
                actor=actor,
                kind=kind,
                title=rendered[normalize_locale(locales.get(recipient_id, ""))][0],
                body=rendered[normalize_locale(locales.get(recipient_id, ""))][1],
                activity=activity,
                pub_cache_key=pub_cache_key,
                pub_name=pub_name,
            )
            for recipient_id in recipient_ids
        ]
    )


class HealthView(APIView):
    """GET /v1/health — liveness probe."""

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes: list = []

    def get(self, request: Request) -> Response:  # noqa: ARG002
        return Response({"status": "ok"})


class PubHoursView(APIView):
    """
    POST /v1/pub-hours
    GET  /v1/pub-hours?name=&lat=&lng=&city=

    Accept a list of pubs and return opening hours + isOpenNow for each.
    Pubs are served from cache when fresh; otherwise enriched synchronously
    up to sync_budget, with the remainder queued as EnrichTask rows.

    The GET answers one pub in the same shape, never fetches synchronously,
    and can be revalidated with If-None-Match.
    """

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pub_hours"

    def get(self, request: Request) -> Response:
        req_serializer = PubInputSerializer(data=request.query_params)
        if not req_serializer.is_valid():
            return Response(req_serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        return self._answer([req_serializer.validated_data], sync_budget=0)

    def post(self, request: Request) -> Response:
        req_serializer = PubHoursRequestSerializer(data=request.data)
        if not req_serializer.is_valid():
            return Response(req_serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        validated = req_serializer.validated_data
        return self._answer(validated["pubs"], sync_budget=validated.get("sync_budget"))

    def _answer(self, pubs: list[dict], sync_budget: int | None) -> Response:
        try:
            results = get_or_enrich(pubs, sync_budget=sync_budget)
        except Exception as exc:  # noqa: BLE001
            logger.error("pub-hours: unexpected error: %s", exc, exc_info=True)
            return _internal_error()

        resp_serializer = PubHoursResponseSerializer({"results": results})
        return Response(resp_serializer.data, status=status.HTTP_200_OK)


class PubReportView(APIView):
    """
    POST /v1/pub-reports

    Save a user report that a Mapy.cz result should no longer be offered by the
    compass. The mobile app also hides the place locally immediately; this
    endpoint makes the block available to later searches and other installs.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pub_reports"

    def post(self, request: Request) -> Response:
        serializer = PubReportRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        identity = _resolve_pub_input(data)
        cache_key = identity.cache_key
        external_id = data.get("external_id") or None

        try:
            report, created = PubReport.objects.update_or_create(
                account=request.user,
                cache_key=cache_key,
                reason=data["reason"],
                defaults={
                    "external_id": external_id,
                    "name": data["name"],
                    "lat": data["lat"],
                    "lng": data["lng"],
                    "city": data.get("city") or None,
                    "address": data.get("address") or None,
                    "active": True,
                },
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-report: unexpected error saving report for cache key %s: %s",
                cache_key,
                exc,
                exc_info=True,
            )
            return _internal_error()

        return Response(
            PubReportSerializer(report).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class PubNameCorrectionView(APIView):
    """
    POST /v1/pub-name-corrections

    Save a user-submitted display-name correction for a pub. The correction is
    applied when /v1/pubs/near serves matching items; the upstream cache remains
    untouched so this is reversible from admin by deactivating the correction.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pub_reports"

    def post(self, request: Request) -> Response:
        serializer = PubNameCorrectionRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition

        data = serializer.validated_data
        identity = _resolve_pub_input(data)
        cache_key = identity.cache_key
        external_id = data.get("external_id") or None

        try:
            with transaction.atomic():
                existing = (
                    PubNameCorrection.objects.select_for_update()
                    .filter(account=request.user, client_id=data["client_id"])
                    .first()
                )
                if existing is not None:
                    return Response(
                        PubNameCorrectionSerializer(existing).data,
                        status=status.HTTP_200_OK,
                    )

                correction = PubNameCorrection.objects.create(
                    account=request.user,
                    client_id=data["client_id"],
                    cache_key=cache_key,
                    external_id=external_id,
                    original_name=data["name"],
                    suggested_name=data["suggested_name"],
                    lat=data["lat"],
                    lng=data["lng"],
                    city=data.get("city") or None,
                    address=data.get("address") or None,
                    active=True,
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-name-correction: unexpected error saving correction for cache key %s: %s",
                cache_key,
                exc,
                exc_info=True,
            )
            return _internal_error()

        return Response(
            PubNameCorrectionSerializer(correction).data,
            status=status.HTTP_201_CREATED,
        )


def _user_added_pub_location_error(*, not_found: bool = False) -> Response:
    # Released clients permanently discard queued writes on 400/422. Keep an
    # unverified address retryable without publishing the device's coordinates.
    return Response(
        {
            "detail": gettext("Polohu podle adresy se nepodařilo ověřit. Zkus to znovu."),
            "code": "location_not_found" if not_found else "geocoding_unavailable",
        },
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


class UserAddedPubView(APIView):
    """
    POST /v1/pubs
    PATCH /v1/pubs/<client_id>

    Add a pub that the local directory does not show. The submitted pub is
    immediately visible to all users through GET /v1/pubs/near, where it is
    mixed into nearby directory results by distance. Auth + throttling mirror
    the existing community contribution endpoint.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "added_pubs"

    def get(self, request: Request) -> Response:
        """Return this account's additions for durable client reconciliation."""

        try:
            pubs = UserAddedPub.objects.filter(account=request.user).order_by("-updated_at")[:100]
            return Response(UserAddedPubSerializer(pubs, many=True).data, status=status.HTTP_200_OK)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "user-added-pub: unexpected error listing own pubs: %s",
                type(exc).__name__,
                exc_info=True,
            )
            return _internal_error()

    def post(self, request: Request) -> Response:
        serializer = UserAddedPubRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition

        data = serializer.validated_data
        city = data.get("city") or ""
        address = data.get("address") or ""

        # Return an already-created idempotent row before making a paid external
        # request. The same check is repeated under a transaction below to close
        # the race between concurrent retries.
        try:
            existing = UserAddedPub.objects.filter(
                account=request.user,
                client_id=data["client_id"],
            ).first()
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "user-added-pub: idempotency lookup failed: %s",
                type(exc).__name__,
                exc_info=True,
            )
            return _internal_error()
        if existing is not None:
            return Response(UserAddedPubSerializer(existing).data, status=status.HTTP_200_OK)

        if "lat" in data and "lng" in data:
            lat = data["lat"]
            lng = data["lng"]
            location_source = UserAddedPub.LocationSource.USER_PIN
            google_place_id = ""
            location_synced_at = None
            if address and data.get("location_source") != "map_pin":
                try:
                    resolved = resolve_user_added_pub_location(
                        name=data["name"],
                        address=address,
                        city=city,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "user-added-pub: create location verification unavailable: %s",
                        type(exc).__name__,
                    )
                    return _user_added_pub_location_error()
                if resolved is None:
                    return _user_added_pub_location_error(not_found=True)

                # Legacy clients send device GPS alongside an entered address.
                # Even a nearby GPS point may belong to a different building.
                lat = resolved.lat
                lng = resolved.lng
                city = resolved.city
                address = resolved.address
                location_source = UserAddedPub.LocationSource.GOOGLE_GEOCODE
                google_place_id = resolved.place_id
                location_synced_at = dj_timezone.now()
        elif address and city:
            try:
                resolved = resolve_user_added_pub_location(
                    name=data["name"],
                    address=address,
                    city=city,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "user-added-pub: Google geocoding unavailable: %s",
                    type(exc).__name__,
                )
                return _user_added_pub_location_error()
            if resolved is None:
                return _user_added_pub_location_error(not_found=True)
            lat = resolved.lat
            lng = resolved.lng
            city = resolved.city
            address = resolved.address
            location_source = UserAddedPub.LocationSource.GOOGLE_GEOCODE
            google_place_id = resolved.place_id
            location_synced_at = dj_timezone.now()
        cache_key = geohash8(lat, lng)
        existing_identity = resolve_pub_identity(
            cache_key,
            data["name"],
            lat=lat,
            lng=lng,
            city=city,
            external_id=google_place_id,
        )

        try:
            with transaction.atomic():
                existing = (
                    UserAddedPub.objects.select_for_update()
                    .filter(account=request.user, client_id=data["client_id"])
                    .first()
                )
                if existing is not None:
                    return Response(
                        UserAddedPubSerializer(existing).data,
                        status=status.HTTP_200_OK,
                    )

                pub, created = UserAddedPub.objects.update_or_create(
                    account=request.user,
                    client_id=data["client_id"],
                    defaults={
                        "cache_key": cache_key,
                        "name": data["name"],
                        "lat": lat,
                        "lng": lng,
                        "location_source": location_source,
                        "google_place_id": google_place_id,
                        "location_synced_at": location_synced_at,
                        "city": city,
                        "address": address,
                        # Keep an offline/late duplicate submission for audit,
                        # but never let it re-open an alias hidden by a merge.
                        "active": existing_identity.canonical_id is None,
                    },
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "user-added-pub: unexpected error saving pub for cache key %s: %s",
                cache_key,
                exc,
                exc_info=True,
            )
            return _internal_error()

        return Response(
            UserAddedPubSerializer(pub).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def patch(self, request: Request, client_id: uuid.UUID) -> Response:
        serializer = UserAddedPubRenameRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition

        # Resolve ownership before a potentially billable geocode. The locked
        # lookup below repeats the same owner filter before writing.
        try:
            owned_pub = UserAddedPub.objects.filter(
                account=request.user,
                client_id=client_id,
            ).first()
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "user-added-pub: unexpected error loading pub %s for edit: %s",
                client_id,
                exc,
                exc_info=True,
            )
            return _internal_error()
        if owned_pub is None:
            return Response(
                {"detail": "User-added pub not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        data = serializer.validated_data
        resolved = None
        if "address" in data:
            try:
                resolved = resolve_user_added_pub_location(
                    name=data.get("name", owned_pub.name),
                    address=data["address"],
                    city=data["city"],
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "user-added-pub: edit geocoding unavailable: %s",
                    type(exc).__name__,
                )
                return _user_added_pub_location_error()
            if resolved is None:
                return _user_added_pub_location_error(not_found=True)

            verify_max_km = 0.5
            if _haversine_km(data["lat"], data["lng"], resolved.lat, resolved.lng) > verify_max_km:
                return Response(
                    {
                        "detail": "The selected point is too far from the entered address.",
                        "code": "location_mismatch",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

        try:
            with transaction.atomic():
                pub = (
                    UserAddedPub.objects.select_for_update()
                    .filter(account=request.user, client_id=client_id)
                    .first()
                )
                if pub is None:
                    return Response(
                        {"detail": "User-added pub not found."},
                        status=status.HTTP_404_NOT_FOUND,
                    )

                update_fields = ["updated_at"]
                if "name" in data:
                    pub.name = data["name"]
                    update_fields.append("name")
                if resolved is not None:
                    # Keep the user's explicitly selected point as the exact pub
                    # location, after Google has verified the typed address is
                    # plausibly nearby. The provider result normalizes address
                    # text and supplies a stable place id.
                    pub.lat = data["lat"]
                    pub.lng = data["lng"]
                    pub.cache_key = geohash8(pub.lat, pub.lng)
                    pub.city = resolved.city or data["city"]
                    pub.address = resolved.address or data["address"]
                    pub.location_source = UserAddedPub.LocationSource.USER_PIN
                    pub.google_place_id = resolved.place_id
                    pub.location_synced_at = dj_timezone.now()
                    update_fields.extend(
                        [
                            "lat",
                            "lng",
                            "cache_key",
                            "city",
                            "address",
                            "location_source",
                            "google_place_id",
                            "location_synced_at",
                        ]
                    )
                pub.save(update_fields=update_fields)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "user-added-pub: unexpected error editing pub %s: %s",
                client_id,
                exc,
                exc_info=True,
            )
            return _internal_error()

        return Response(UserAddedPubSerializer(pub).data, status=status.HTTP_200_OK)


_MAX_HISTORICAL_BEERS = 24


def _historical_beers_after_menu_replacement(
    *,
    current: list[dict],
    replacement: list[dict],
    historical: list[dict],
) -> list[dict]:
    """Archive rows removed by a confirmed full-menu write.

    `beers` remains the released API's current-menu field. This helper keeps a
    bounded, de-duplicated memory of removed rows and drops any historical row
    that the new menu confirms is back on tap.
    """
    replacement_keys = {beer_menu_identity(beer) for beer in replacement}
    removed = [beer for beer in current if beer_menu_identity(beer) not in replacement_keys]

    next_historical: list[dict] = []
    seen: set[tuple[str, int | None]] = set()
    for beer in [*removed, *historical]:
        identity = beer_menu_identity(beer)
        if not identity[0] or identity in replacement_keys or identity in seen:
            continue
        seen.add(identity)
        next_historical.append(beer)
        if len(next_historical) >= _MAX_HISTORICAL_BEERS:
            break
    return next_historical


def _community_row_for_update(
    cache_key: str, name: str, create_with: dict | None = None
) -> tuple[PubCommunityData | None, bool]:
    """This pub's menu and hours row, locked; other pubs in the cell keep theirs.

    With ``create_with`` a missing row is created from those fields. Returns
    the row and whether it was created here.
    """
    rows = PubCommunityData.objects.select_for_update().filter(cache_key=cache_key).order_by("pk")
    row = matching_pub_row(rows, name)
    if row is not None or create_with is None:
        return row, False
    try:
        with transaction.atomic():
            return PubCommunityData.objects.create(cache_key=cache_key, **create_with), True
    except IntegrityError:
        row = PubCommunityData.objects.select_for_update().get(
            cache_key=cache_key, name_key=normalize_pub_name(create_with["name"])
        )
        return row, False


def _alias_menu_rows_for_update(identity, own_row: PubCommunityData | None) -> list[PubCommunityData]:
    """Menus kept under this pub's older identities, locked.

    /v1/pub-hours shows their beers merged with the current one, so a beer
    taken off or fixed must change in them too or it would show up again.
    """
    if identity.canonical_id is None:
        return []
    names_by_key: dict[str, set[str]] = {}
    for alias_key, name_key in identity.aliases:
        names_by_key.setdefault(alias_key, set()).add(name_key)
    rows = PubCommunityData.objects.select_for_update().filter(
        cache_key__in=list(names_by_key)
    ).order_by("pk")
    if own_row is not None:
        rows = rows.exclude(pk=own_row.pk)
    return [row for row in rows if row.name_key in names_by_key[row.cache_key]]


def _shown_menu(data: dict) -> dict:
    """The pub's menu as people see it, merged duplicates included."""
    return get_cached_pub_details(
        [
            {
                "name": data["name"],
                "lat": data["lat"],
                "lng": data["lng"],
                "city": data.get("city") or None,
            }
        ],
        include_next_change=False,
    )[0] or {}


def _restore_left_out_volumes(beers: list[dict], shown: list[dict]) -> list[dict]:
    """Give a row sent without a size the odd size the same beer has on the menu.

    Released apps up to 2.3 save the whole menu they showed and leave out any
    size outside ALLOWED_BEER_VOLUMES_ML, so an edit there would wipe a 0,47 l
    someone typed. A row with the same price wins. Newer apps send every size
    and say so with ``beer_sizes_complete``.
    """
    odd = [
        beer
        for beer in shown
        if beer.get("volume_ml") is not None and beer["volume_ml"] not in ALLOWED_BEER_VOLUMES_ML
    ]
    sent = {beer_menu_identity(beer) for beer in beers}
    result = []
    for beer in beers:
        if beer.get("volume_ml") is None:
            name = beer_menu_identity(beer)[0]
            same = [row for row in odd if beer_menu_identity(row)[0] == name and beer_menu_identity(row) not in sent]
            match = next((row for row in same if row.get("price_czk") == beer.get("price_czk")), same[0] if same else None)
            if match is not None:
                odd.remove(match)
                sent.add(beer_menu_identity(match))
                beer = {**beer, "volume_ml": match["volume_ml"]}
        result.append(beer)
    return result


def _apply_beer_change(current: list[dict], change: dict) -> list[dict]:
    """Apply one fixed or removed beer to the menu as it is now.

    A beer that is no longer on the menu stays as it is: the change was made
    against an older list. A fix keeps the stored name; moving a row to a size
    the menu already has replaces that row, one row per beer and size.
    """
    target = beer_menu_identity({"name": change["name"], "volume_ml": change.get("volume_ml")})
    on_menu = next((beer for beer in current if beer_menu_identity(beer) == target), None)
    if on_menu is None:
        return list(current)
    if change["action"] == "remove":
        return [beer for beer in current if beer_menu_identity(beer) != target]

    fixed = {
        "name": on_menu.get("name"),
        "price_czk": change["price_czk"],
        "volume_ml": change["new_volume_ml"] if "new_volume_ml" in change else on_menu.get("volume_ml"),
    }
    fixed_key = beer_menu_identity(fixed)
    result: list[dict] = []
    for beer in current:
        key = beer_menu_identity(beer)
        if key == target:
            if fixed not in result:
                result.append(fixed)
        elif key != fixed_key:
            result.append(beer)
    return result


def _community_response_body(
    record: PubCommunityData | None,
    cache_key: str,
    *,
    xp_awarded: int = 0,
    mapper: dict | None = None,
) -> dict:
    return PubCommunityResponseSerializer(
        {
            "cache_key": record.cache_key if record else cache_key,
            "hours": record.hours_json if record else None,
            "beers": (record.beers or []) if record else [],
            "historical_beers": (record.historical_beers or []) if record else [],
            "beers_updated_at": record.beers_updated_at if record else None,
            "beer_menu_rotates": record.beer_menu_rotates if record else False,
            "hours_updated_at": record.hours_updated_at if record else None,
            "xp_awarded": xp_awarded,
            "mapper": mapper,
        }
    ).data


class PubCommunityView(APIView):
    """
    POST /v1/pub-community

    Accept community-contributed opening hours and/or a list of beers on tap for
    a pub. Contributions go LIVE IMMEDIATELY (no approval queue): the per-pub
    PubCommunityData row is upserted and full history is appended to
    PubContributionLog for audit / revert. With ``beer_change`` only that one
    beer changes on the current menu; the sent ``beers`` list is ignored. Community opening hours take
    precedence over firmy.cz data in the /v1/pub-hours read path.

    Auth: Bearer token (per-account). Idempotent on (account, client_id, kind):
    re-POSTing the same client_id never duplicates a log row. Throttled per-IP
    (scope "community").
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "community"

    def post(self, request: Request) -> Response:
        match_cache = BeerCatalogMatchCache()
        serializer = PubCommunityRequestSerializer(
            data=request.data,
            context={"beer_match_cache": match_cache},
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition

        data = serializer.validated_data
        identity = _resolve_pub_input(data)
        cache_key = identity.cache_key
        has_hours = data.get("hours") is not None
        has_beers = "beers" in data
        change = data.get("beer_change")
        beers = data.get("beers")
        now = dj_timezone.now()

        # Menus whose brand/product and price indexes follow this write. They are
        # synced after the menu commits, as before: syncing them while holding
        # the menu would lock in the opposite order to account deletion.
        index_rows: list[PubCommunityData] = []
        try:
            with transaction.atomic():
                # Drink writes lock the account and then the menu: same order
                # here, so the two never wait on each other in a circle.
                Account.objects.select_for_update().filter(pk=request.user.pk).first()
                if change is not None:
                    already_done = PubContributionLog.objects.filter(
                        account=request.user,
                        client_id=data["client_id"],
                        kind=PubContributionLog.Kind.BEERS,
                    ).exists()
                    if already_done:
                        # A retry of a step that already went through never runs
                        # twice; it only finishes the index sync, which may have
                        # failed after the menu was saved.
                        has_beers = False
                        previous = matching_pub_row(
                            PubCommunityData.objects.filter(cache_key=cache_key), identity.name
                        )
                        index_rows = [
                            row
                            for row in [previous, *_alias_menu_rows_for_update(identity, previous)]
                            if row is not None
                        ]
                    else:
                        # The row exists and is locked before the change is worked
                        # out, so two first changes of an imported menu apply one
                        # after another instead of overwriting each other.
                        previous, created_for_change = _community_row_for_update(
                            cache_key,
                            identity.name,
                            create_with={
                                "name": identity.name,
                                "lat": identity.lat,
                                "lng": identity.lng,
                                "city": identity.city or None,
                                "external_id": identity.external_id or None,
                                "account": request.user,
                            },
                        )
                        alias_rows = _alias_menu_rows_for_update(identity, previous)
                        # The change applies to the menu people see for this pub.
                        shown = _shown_menu(data)
                        current_beers = list(shown.get("beers") or [])
                        historical = list(shown.get("historical_beers") or [])
                        beers = _apply_beer_change(current_beers, change)
                        if beers != current_beers:
                            # Logged as done, so a retry never applies it again.
                            PubContributionLog.objects.create(
                                account=request.user,
                                client_id=data["client_id"],
                                kind=PubContributionLog.Kind.BEERS,
                                cache_key=cache_key,
                                name=data["name"],
                                lat=data["lat"],
                                lng=data["lng"],
                                payload={"beers": beers, "beer_change": change},
                            )
                            for alias_row in alias_rows:
                                alias_beers = _apply_beer_change(list(alias_row.beers or []), change)
                                if alias_beers == list(alias_row.beers or []):
                                    continue
                                alias_row.historical_beers = (
                                    _historical_beers_after_menu_replacement(
                                        current=list(alias_row.beers or []),
                                        replacement=alias_beers,
                                        historical=list(alias_row.historical_beers or []),
                                    )
                                )
                                alias_row.beers = alias_beers
                                alias_row.save(update_fields=["beers", "historical_beers"])
                                # Its own log: rebuilding this menu after an account
                                # deletion must not bring the beer back.
                                PubContributionLog.objects.create(
                                    account=request.user,
                                    client_id=uuid.uuid5(
                                        data["client_id"], f"alias:{alias_row.cache_key}:{alias_row.name_key}"
                                    ),
                                    kind=PubContributionLog.Kind.BEERS,
                                    cache_key=alias_row.cache_key,
                                    name=alias_row.name,
                                    lat=alias_row.lat,
                                    lng=alias_row.lng,
                                    payload={"beers": alias_beers, "beer_change": change},
                                )
                                index_rows.append(alias_row)
                        else:
                            # Gone or unchanged already: nothing to write for the menu.
                            has_beers = False
                            if created_for_change:
                                previous.delete()
                                previous = None
                else:
                    previous, _ = (
                        _community_row_for_update(cache_key, identity.name)
                        if has_beers
                        else (None, False)
                    )
                    current_beers = list(previous.beers or []) if previous else []
                    historical = list(previous.historical_beers or []) if previous else []
                    if has_beers:
                        if not data.get("beer_sizes_complete"):
                            beers = _restore_left_out_volumes(
                                beers, list(_shown_menu(data).get("beers") or [])
                            )
                        # Two spellings of one beer at one volume ("Primátor 11"
                        # and "Primátor 11°") are one menu row; the first one wins.
                        beers = dedupe_beer_menu(beers)

                defaults = {
                    "name": identity.name,
                    "lat": identity.lat,
                    "lng": identity.lng,
                    "city": identity.city or None,
                    "external_id": identity.external_id or None,
                    "account": request.user,
                }
                if has_hours:
                    hours_json = data["hours"]
                    defaults["hours_json"] = hours_json
                    defaults["opening_hours_raw"] = community_hours_to_osm(hours_json)
                    defaults["hours_updated_at"] = now
                if has_beers:
                    defaults["historical_beers"] = _historical_beers_after_menu_replacement(
                        current=current_beers,
                        replacement=beers,
                        historical=historical,
                    )
                    defaults["beers"] = beers
                    defaults["beers_updated_at"] = now
                    if "beer_menu_rotates" in data:
                        defaults["beer_menu_rotates"] = data["beer_menu_rotates"]

                record = previous
                if has_hours or has_beers:
                    if record is None:
                        record, _ = _community_row_for_update(
                            cache_key, identity.name, create_with=defaults
                        )
                    for field, value in defaults.items():
                        setattr(record, field, value)
                    record.save()

                    # Append idempotent history rows, one per submitted kind.
                    if has_hours:
                        PubContributionLog.objects.get_or_create(
                            account=request.user,
                            client_id=data["client_id"],
                            kind=PubContributionLog.Kind.HOURS,
                            defaults={
                                "cache_key": cache_key,
                                "name": data["name"],
                                "lat": data["lat"],
                                "lng": data["lng"],
                                "payload": data["hours"],
                            },
                        )
                    if has_beers:
                        if change is None:
                            beer_log_payload = beers
                            if "beer_menu_rotates" in data:
                                beer_log_payload = {
                                    "beers": beers,
                                    "beer_menu_rotates": data["beer_menu_rotates"],
                                }
                            PubContributionLog.objects.get_or_create(
                                account=request.user,
                                client_id=data["client_id"],
                                kind=PubContributionLog.Kind.BEERS,
                                defaults={
                                    "cache_key": cache_key,
                                    "name": data["name"],
                                    "lat": data["lat"],
                                    "lng": data["lng"],
                                    "payload": beer_log_payload,
                                },
                            )
                        index_rows.insert(0, record)

            pub_cache_keys = {cache_key, *identity.cache_keys}
            known_product_ids = None
            written_product_ids: set[int] = set()
            if index_rows:
                try:
                    known_product_ids = pub_product_ids(pub_cache_keys)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "pub-community: beer watch snapshot failed for cache key %s: %s",
                        cache_key,
                        exc,
                    )
            for index_row in index_rows:
                written_product_ids |= sync_pub_beer_indexes_for_menu(
                    cache_key=index_row.cache_key,
                    data={
                        **data,
                        "name": index_row.name,
                        "lat": index_row.lat,
                        "lng": index_row.lng,
                        "city": index_row.city,
                        "external_id": index_row.external_id,
                    },
                    beers=list(index_row.beers or []),
                    source=PubBeerBrand.Source.COMMUNITY,
                    account=request.user,
                    match_cache=match_cache,
                )
                _upsert_price_index_from_row(
                    index_row,
                    observed_at=now,
                    source=PubPriceIndex.Source.COMMUNITY,
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-community: unexpected error saving contribution for cache key %s: %s",
                cache_key,
                exc,
                exc_info=True,
            )
            return _internal_error()

        if known_product_ids is not None:
            try:
                record_new_tap_events(
                    cache_keys=pub_cache_keys,
                    known_product_ids=known_product_ids,
                    written_product_ids=written_product_ids,
                    cache_key=cache_key,
                    pub_name=identity.name or data["name"],
                    lat=identity.lat if identity.lat is not None else data["lat"],
                    lng=identity.lng if identity.lng is not None else data["lng"],
                    contributor=request.user,
                    observed_at=now,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "pub-community: beer watch event failed for cache key %s: %s", cache_key, exc
                )

        if not has_hours and not has_beers:
            return Response(_community_response_body(record, cache_key), status=status.HTTP_200_OK)

        # ── Mapér XP (additive; an XP failure must never break a saved edit) ──
        xp_awarded = 0
        mapper = None
        try:
            pub_identity_key = _pub_identity_key(cache_key, identity.name)
            kinds: set[str] = set()
            if has_hours:
                kinds.add(PubCommunityXpLedger.Kind.HOURS)
            if has_beers:
                kinds.add(PubCommunityXpLedger.Kind.BEERS)
            xp_awarded = _award_community_xp(request.user, cache_key, pub_identity_key, kinds)
            record_xp_event(
                request.user.pk,
                reason=XpEvent.Reason.COMMUNITY,
                amount=xp_awarded,
                cache_key=cache_key,
                pub_name=identity.name or data["name"],
            )
            stats, _ = AccountUsageStats.objects.get_or_create(account=request.user)
            mapper = maper_snapshot(stats.mapper_xp, _mapper_counters(stats))
        except Exception as exc:  # noqa: BLE001
            logger.warning("pub-community: XP award failed for cache key %s: %s", cache_key, exc)

        body = _community_response_body(record, cache_key, xp_awarded=xp_awarded, mapper=mapper)
        return Response(body, status=status.HTTP_200_OK)


class BeerBrandSuggestView(APIView):
    """
    GET /v1/beer-brands/suggest

    Lightweight canonical beer-brand suggestions for manual beer entry. Public
    and read-only; failures are non-critical because the mobile form remains
    free-text.
    """

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "beer_brands"

    def get(self, request: Request) -> Response:
        query = BeerBrandSuggestQuerySerializer(data=request.query_params)
        if not query.is_valid():
            return Response(query.errors, status=status.HTTP_400_BAD_REQUEST)

        data = query.validated_data
        limit = data["limit"]
        brands = suggest_beers(
            data.get("q") or "",
            brewery=data.get("brewery") or "",
            limit=limit,
        )
        if "lat" in data and not data.get("brewery"):
            menu_names = _nearby_menu_beer_suggestions(
                data.get("q") or "",
                lat=data["lat"],
                lng=data["lng"],
                radius_km=data["radius_km"],
                limit=limit,
            )
            # Keep room for nearby menu names; the catalog still leads.
            catalog_slots = limit - min(len(menu_names), limit // 2)
            brands = [*brands[:catalog_slots], *menu_names][:limit]
        return Response(
            {"suggestions": BeerBrandSuggestionSerializer(brands, many=True).data},
            status=status.HTTP_200_OK,
        )


# Mirror the community menu cap (serializers._MAX_BEERS): a community beer menu
# holds at most 12 entries. When the menu is full a drink is still logged, but
# the merge is skipped.
_MAX_MENU_BEERS = 12


def _merge_drink_into_menu(beers: list[dict], beer: dict) -> bool:
    """Merge one drunk ``beer`` into a community ``beers`` menu list IN PLACE.

    The match key is ``beer_menu_identity``: the name without case, accents,
    punctuation or the degree sign, plus the exact volume (None matches None),
    so "Primátor 11" updates an existing "Primátor 11°" row instead of adding a
    second one. On a match the existing entry keeps its name and its
    ``price_czk`` is updated to the posted price. Otherwise the
    beer is appended IF the menu has room (< 12 entries); a full menu is left
    untouched.

    Every entry is kept in the canonical CommunityBeerSerializer shape (all three
    keys ``name`` / ``price_czk`` / ``volume_ml`` present).

    Returns True if the list was changed (price updated or beer appended), False
    if nothing changed (no match and the menu was full).
    """
    posted_key = beer_menu_identity(beer)
    for entry in beers:
        if beer_menu_identity(entry) == posted_key:
            entry["price_czk"] = beer["price_czk"]
            return True

    if len(beers) >= _MAX_MENU_BEERS:
        return False

    beers.append(
        {
            "name": beer["name"],
            "price_czk": beer["price_czk"],
            "volume_ml": beer.get("volume_ml"),
        }
    )
    return True


def _increment_pivar_xp(account: Account, amount: int) -> int:
    """F()-increment durable Pivař XP and return the fresh total."""
    stats, _ = AccountUsageStats.objects.get_or_create(account=account)
    if amount > 0:
        AccountUsageStats.objects.filter(pk=stats.pk).update(pivar_xp=F("pivar_xp") + amount)
        # The account row lock serializes every XP source for this account, so
        # the value read by get_or_create plus this F() award is the fresh total.
        stats.pivar_xp += amount
    return int(stats.pivar_xp)


def _pivar_envelope(account: Account, xp_awarded: int) -> dict:
    """Compact write response with this request's authoritative award."""
    stats, _ = AccountUsageStats.objects.get_or_create(account=account)
    return {**pivar_snapshot(stats.pivar_xp), "xp_awarded": xp_awarded}


def _drink_pivar_award(
    *,
    account: Account,
    drank_at: datetime,
    is_suspect: bool,
    drink_type: str,
    cache_key: str | None,
    beer_brand: BeerBrand | None,
    place_context: str,
) -> int:
    """Compute one new DrinkLog's XP from prior rows only.

    The caller holds the account row lock, so concurrent writes for one account
    cannot both observe the same "first" state. Suspect rows intentionally skip
    every added existence query and award no XP.
    """
    if is_suspect:
        return 0

    prior_drinks = DrinkLog.objects.filter(account=account)
    day_start, day_end = drinking_day_bounds(drank_at)
    daily = prior_drinks.filter(
        drank_at__gte=day_start,
        drank_at__lt=day_end,
    ).aggregate(
        drinks=Count("id"),
        beers=Count("id", filter=Q(drink_type=DrinkLog.DrinkType.BEER)),
    )
    prior_day_drinks = int(daily["drinks"] or 0)
    prior_day_beers = int(daily["beers"] or 0)

    award = settings.PIVAR_XP_EVENING if prior_day_drinks == 0 else 0
    if (
        drink_type == DrinkLog.DrinkType.BEER
        and prior_day_drinks > 0
        and 1 <= prior_day_beers < settings.PIVAR_XP_EXTRA_BEER_DAILY_CAP + 1
    ):
        award += settings.PIVAR_XP_EXTRA_BEER

    if cache_key is not None:
        pub_history = (
            Account.objects.filter(pk=account.pk)
            .annotate(
                has_drink_pub=Exists(
                    DrinkLog.objects.filter(
                        account_id=OuterRef("pk"),
                        cache_key=cache_key,
                    )
                ),
                has_visit_pub=Exists(
                    PubVisit.objects.filter(
                        account_id=OuterRef("pk"),
                        cache_key=cache_key,
                    )
                ),
            )
            .values("has_drink_pub", "has_visit_pub")
            .get()
        )
        if not pub_history["has_drink_pub"] and not pub_history["has_visit_pub"]:
            award += settings.PIVAR_XP_NEW_PUB

    if beer_brand is not None and not prior_drinks.filter(beer_brand=beer_brand).exists():
        award += settings.PIVAR_XP_NEW_BRAND

    if (
        place_context != DrinkLog.PlaceContext.PUB
        and not prior_drinks.filter(place_context=place_context).exists()
    ):
        award += settings.PIVAR_XP_CONTEXT_FIRST
    return award


def _award_first_diary_event_xp(
    *,
    account: Account,
    event_model,
    timestamp_field: str,
    occurred_at: datetime,
    amount: int,
) -> int:
    """Award a photo/check-in only when no prior event exists that drinking day."""
    day_start, day_end = drinking_day_bounds(occurred_at)
    had_event = event_model.objects.filter(
        account=account,
        **{
            f"{timestamp_field}__gte": day_start,
            f"{timestamp_field}__lt": day_end,
        },
    ).exists()
    awarded = amount if not had_event else 0
    record_xp_event(
        account.pk,
        reason=XpEvent.Reason.PHOTO if event_model is BeerPhoto else XpEvent.Reason.CHECKIN,
        amount=awarded,
    )
    return _increment_pivar_xp(account, awarded)


_PARTY_ENTRY_CLOCK_GRACE = timedelta(minutes=10)
_PARTY_ENTRY_MAX_DURATION = timedelta(hours=24)


def _party_evening_for_entry(
    account: Account,
    code: str | None,
    *,
    occurred_at: datetime,
    occurred_until: datetime | None = None,
) -> PartyEvening | None:
    """Resolve the table an offline diary entry occurred in, or silently fail.

    Upload time is deliberately irrelevant: a phone may regain signal after the
    host has ended the evening.  The client-supplied occurrence time must still
    overlap the bounded table/membership window, so knowing an old join code is
    never enough to attach a row.  This only returns an FK target; it never
    changes the evening or membership state.
    """
    if not code or account.ghost_mode or account.status != Account.Status.ACTIVE:
        return None

    membership = (
        PartyEveningMember.objects.select_related("evening__host")
        .filter(account=account)
        .filter(
            Q(evening__join_code=code.upper())
            | Q(evening__codes__join_code=code.upper())
        )
        .distinct()
        .first()
    )
    if membership is None:
        return None
    return _party_evening_for_membership(
        account,
        membership,
        occurred_at=occurred_at,
        occurred_until=occurred_until,
    )


def _party_evening_for_membership(
    account: Account,
    membership: PartyEveningMember,
    *,
    occurred_at: datetime,
    occurred_until: datetime | None = None,
) -> PartyEvening | None:
    evening = membership.evening
    host = evening.host
    if (
        host is None
        or host.ghost_mode
        or host.status != Account.Status.ACTIVE
        or evening.host_id in _blocked_account_ids(account)
    ):
        return None

    # An inconsistent inactive row without an end timestamp has no trustworthy
    # historical window. Likewise an inactive membership without ``left_at``
    # cannot prove when the caller still belonged to the table.
    if not evening.active and evening.ended_at is None:
        return None
    if not membership.active and membership.left_at is None:
        return None

    entry_end = occurred_until or occurred_at
    if entry_end < occurred_at:
        return None
    if occurred_until is not None and entry_end - occurred_at > _PARTY_ENTRY_MAX_DURATION:
        return None

    # The host's membership row is created when an offline create request
    # reaches the server, while ``started_at`` is the client-captured beginning
    # of the evening. Guests can only join online, so their server join time is
    # the privacy boundary.
    membership_started_at = (
        evening.started_at if evening.host_id == account.id else membership.joined_at
    )
    window_start = max(evening.started_at, membership_started_at) - _PARTY_ENTRY_CLOCK_GRACE
    window_ends = [
        evening.started_at + _PARTY_ENTRY_MAX_DURATION + _PARTY_ENTRY_CLOCK_GRACE,
    ]
    if evening.ended_at is not None:
        window_ends.append(evening.ended_at + _PARTY_ENTRY_CLOCK_GRACE)
    else:
        window_ends.append(dj_timezone.now() + _PARTY_ENTRY_CLOCK_GRACE)
    if membership.left_at is not None:
        # Leaving is an explicit privacy boundary. Unlike clock skew around the
        # table itself, no grace is allowed after it.
        window_ends.append(membership.left_at)
    window_end = min(window_ends)

    if entry_end < window_start or occurred_at > window_end:
        return None
    return evening


def _locked_party_evening_for_entry(
    account: Account,
    code: str | None,
    *,
    occurred_at: datetime,
    occurred_until: datetime | None = None,
) -> PartyEvening | None:
    """Resolve and lock an entry's evening after its Account row is locked.

    Account merges lock the complete shared tree before its evenings. Keeping
    this Account -> Evening order prevents a resolved parent from being merged
    away between the privacy check and the diary-row insert.
    """

    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("party entry resolution requires transaction.atomic()")
    evening = _party_evening_for_entry(
        account,
        code,
        occurred_at=occurred_at,
        occurred_until=occurred_until,
    )
    if evening is None:
        return None
    return (
        PartyEvening.objects.select_for_update(of=("self",))
        .filter(pk=evening.pk)
        .first()
    )


# Stable explicit reason for a drink that hit the anti-abuse daily hard cap.
# The row is still persisted as the account's private diary entry; only public
# side effects (XP, community menu, shared evening) are withheld.
_DAILY_HARD_CAP_REASON = "daily_hard_cap"
_MANUAL_SUSPECT_REASON = "manual"


def _retime_drink(account: Account, drink: DrinkLog, requested_at: datetime) -> None:
    if requested_at == drink.drank_at:
        return
    flags = evaluate_drink_flags(
        account,
        requested_at,
        dj_timezone.now(),
        drink.drink_type,
        exclude_pk=drink.pk,
        logged_at=drink.created_at,
    )
    if flags.drank_at == drink.drank_at:
        return
    drink.drank_at = flags.drank_at
    if flags.hard_limited:
        drink.is_suspect = True
        if drink.suspect_reason != _MANUAL_SUSPECT_REASON:
            drink.suspect_reason = _DAILY_HARD_CAP_REASON
        drink.party_evening = None
        return
    if flags.is_suspect and not drink.is_suspect:
        drink.is_suspect = True
        drink.suspect_reason = flags.suspect_reason
    if drink.party_evening_id is not None and not _party_link_holds(account, drink):
        drink.party_evening = None


def _party_link_holds(account: Account, drink: DrinkLog) -> bool:
    if not account.share_drinks_with_parta or account.ghost_mode:
        return False
    membership = (
        PartyEveningMember.objects.select_related("evening__host")
        .filter(account=account, evening_id=drink.party_evening_id)
        .first()
    )
    if membership is None:
        return False
    evening = _party_evening_for_membership(account, membership, occurred_at=drink.drank_at)
    return evening is not None


def _added_after_its_day(drank_at: datetime, logged_at: datetime) -> bool:
    return drinking_day(drank_at) < drinking_day(logged_at)


def _drink_index_inputs(drink: DrinkLog) -> tuple:
    return (
        drink.cache_key,
        drink.beer_brand_key,
        drink.beer_product_key,
        drink.drink_type,
        drink.beer_name,
        drink.price_czk,
        drink.volume_ml,
        drink.is_suspect,
    )


def _drink_item(drink: DrinkLog) -> dict:
    """Serialize one DrinkLog to the wire shape the mobile app expects."""
    return {
        "client_id": str(drink.client_id),
        "evening_client_id": str(drink.evening_client_id) if drink.evening_client_id else None,
        "cache_key": drink.cache_key,
        "name": drink.name,
        "lat": drink.lat,
        "lng": drink.lng,
        "city": drink.city,
        "external_id": drink.external_id,
        "place_context": drink.place_context,
        "drink_type": drink.drink_type,
        "beer": {
            "name": drink.beer_name,
            "price_czk": drink.price_czk,
            "volume_ml": drink.volume_ml,
            "serving_type": drink.serving_type,
        },
        "drank_at": drink.drank_at.isoformat(),
        "is_suspect": drink.is_suspect,
    }


class DrinksView(APIView):
    """
    GET    /v1/drinks
    POST   /v1/drinks
    PATCH  /v1/drinks/<client_id>
    DELETE /v1/drinks/<client_id>

    Log one categorized drink via the in-app counter. Beer remains the default
    for released clients and is merged into PubCommunityData.beers. Soft drinks
    and shots are stored privately without touching beer menus or catalogues.
    GET returns the calling account's private rows for cross-device/offline
    reconciliation; it never exposes another account's diary.

    The daily hard cap (settings.DRINK_DAILY_HARD_CAP) is an anti-abuse and
    public-fairness limit, not a private-diary limit: a candidate beyond it is
    still persisted idempotently as ``is_suspect=True`` with reason
    "daily_hard_cap", but with zero XP, no community merge, and no shared
    party evening. It answers 201 with ``limited: true`` so released offline
    queues drop the item as delivered instead of discarding the record on a
    permanent 422. Responses carry additive ``limited`` for both accepted and
    duplicate outcomes.

    Auth: Bearer token (per-account), or the signed-in web's session with
    CSRF (additive, the bearer path is unchanged). Idempotent on (account, client_id): a
    replayed client_id returns 200 ``duplicate: true`` with NO repeated side
    effects (no second log row, no second merge). Throttled per-IP (scope
    "drinks").

    The menu merge NEVER touches PubCommunityData.hours and is guarded by
    names_match so a different business in the same ~38 m geohash cell does not
    inherit the menu — in that case the drink is logged but the merge is skipped.
    A drink that reaches the server after its drinking day (04:00 Prague) ended
    stays private too: its price is not today's price.

    DELETE removes the per-user DrinkLog row for (account, client_id) — used when
    the in-app minus button decrements a beer that was already delivered. It is
    idempotent (a missing row is a success with ``deleted: false``, so the
    client's offline delete queue can retry safely) and NEVER touches
    PubCommunityData: the contributed price was real community data and stays.

    PATCH edits one private DrinkLog row of the account: its beer name, type,
    price, volume and serving, its time (``drank_at``) and, for a pub drink, its pub
    (``name``/``lat``/``lng``, resolved to the canonical ``cache_key`` like
    POST). It answers ``updated: false`` for an unknown client_id and is safe to
    resend. It NEVER writes PubCommunityData or PubPriceIndex, so a moved drink
    never adds a second price to a menu, and never awards or takes back XP. A
    new time re-runs the abuse flags, which PATCH only ever adds, and keeps the
    party link only while POST would still link the drink to that evening;
    PATCH never links a new one. The brand/product indexes of the old and new
    pub follow the row under the same gates as POST, and only when a value they
    read changed.

    UGC consent: the private log (and the 201/duplicate responses) is offline
    core and never gated. A request carrying the current policy header from an
    account without matching acceptance still gets its DrinkLog, but skips all
    public side effects — community menu merge, brand/product/price indexes and
    the contributor pointer. Headerless legacy clients keep released behavior.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "drinks"

    def get(self, request: Request) -> Response:
        """Return the account's authoritative private drink snapshot.

        The mobile app reconciles this owner-only list with its offline queue by
        ``client_id`` after sign-in. Keeping the read on the existing endpoint is
        additive for released clients and mirrors GET /v1/pub-visits.

        ``?since=<next_since>`` answers with only the drinks changed since that
        read, the IDs deleted since, and the count and hash of all IDs so the
        app can tell its copy is complete. Without it the answer is unchanged.
        """
        drinks = DrinkLog.objects.filter(account=request.user)
        changes, since = _diary_changes_since(request)
        try:
            if changes:
                started = dj_timezone.now()
                changed = drinks if since is None else drinks.filter(updated_at__gt=since)
                live_ids = list(drinks.order_by().values_list("client_id", flat=True))
                body = _diary_changes_envelope(
                    "drinks",
                    [_drink_item(drink) for drink in changed],
                    started=started,
                    full=since is None,
                    live_ids=live_ids,
                    removed=(
                        []
                        if since is None
                        else _diary_removed_since(
                            request.user, OfflineMutationTombstone.Resource.DRINK, since, live_ids
                        )
                    ),
                )
                return Response(body, status=status.HTTP_200_OK)
            rows, page = _optional_snapshot_page(request, drinks)
            items = [_drink_item(drink) for drink in rows]
        except ValueError:
            return Response({"detail": "Invalid pagination."}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001
            logger.error("drinks: unexpected error listing drinks: %s", exc, exc_info=True)
            return _internal_error()
        return Response({"drinks": items, **page}, status=status.HTTP_200_OK)

    def post(self, request: Request) -> Response:
        match_cache = BeerCatalogMatchCache()
        serializer = DrinkRequestSerializer(
            data=request.data,
            context={"beer_match_cache": match_cache},
        )
        if not serializer.is_valid():
            errors = drink_validation_errors(serializer.errors)
            logger.warning("drinks: validation rejected %s", json.dumps(errors))
            return Response(
                {**serializer.errors, "code": "drink_validation_failed", "validation_errors": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = serializer.validated_data
        is_pub = data["place_context"] == DrinkLog.PlaceContext.PUB
        identity = _resolve_pub_input(data) if is_pub else None
        cache_key = identity.cache_key if identity is not None else None
        beer = data["beer"]
        drink_type = data["drink_type"]
        is_beer = drink_type == DrinkLog.DrinkType.BEER
        brand_match = match_beer(beer["name"], match_cache=match_cache) if is_beer else None
        drank_at = data.get("drank_at") or dj_timezone.now()
        # The private DrinkLog is offline core and is never consent-gated; only
        # the public side effects below are. Headerless legacy clients pass.
        may_publish = ugc_may_publish(request)

        try:
            with transaction.atomic():
                # Serialize drink writes for this account. Besides making the
                # daily cap deterministic on Postgres, this keeps the duplicate
                # check strictly before flag evaluation as required by offline
                # idempotency retries.
                account = (
                    Account.objects.select_for_update()
                    .filter(pk=request.user.pk, status=Account.Status.ACTIVE)
                    .first()
                )
                if account is None:
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                tombstoned = OfflineMutationTombstone.objects.filter(
                    account=account,
                    resource=OfflineMutationTombstone.Resource.DRINK,
                    client_id=data["client_id"],
                ).exists()
                if tombstoned:
                    # Additive `removed` lets new clients explain the no-op.
                    # Released clients already treat accepted+duplicate 200 as
                    # success and dequeue the stale payload.
                    DrinkLog.objects.filter(
                        account=account,
                        client_id=data["client_id"],
                    ).delete()
                    return Response(
                        {
                            "accepted": True,
                            "duplicate": True,
                            "removed": True,
                            "cache_key": cache_key,
                            "place_context": data["place_context"],
                            "serving_type": beer["serving_type"],
                            "menu_updated": False,
                            "pivar": _pivar_envelope(account, 0),
                        },
                        status=status.HTTP_200_OK,
                    )
                drink = DrinkLog.objects.filter(
                    account=account,
                    client_id=data["client_id"],
                ).first()
                if drink is not None:
                    return Response(
                        {
                            "accepted": True,
                            "duplicate": True,
                            "limited": drink.suspect_reason == _DAILY_HARD_CAP_REASON,
                            "cache_key": drink.cache_key,
                            "place_context": drink.place_context,
                            "serving_type": drink.serving_type,
                            "menu_updated": False,
                            "pivar": _pivar_envelope(account, 0),
                        },
                        status=status.HTTP_200_OK,
                    )

                flags = evaluate_drink_flags(
                    account,
                    drank_at,
                    dj_timezone.now(),
                    drink_type,
                )
                beer_brand = brand_match.brand if brand_match else None
                row_kwargs = dict(
                    account=account,
                    client_id=data["client_id"],
                    evening_client_id=data.get("evening_client_id"),
                    cache_key=cache_key,
                    name=data.get("name") or "",
                    lat=data.get("lat") if is_pub else None,
                    lng=data.get("lng") if is_pub else None,
                    city=(data.get("city") or "") if is_pub else "",
                    external_id=(data.get("external_id") or "") if is_pub else "",
                    place_context=data["place_context"],
                    serving_type=beer["serving_type"],
                    drink_type=drink_type,
                    beer_name=beer["name"],
                    beer_brand=beer_brand,
                    beer_brand_key=brand_match.brand.key if brand_match else "",
                    beer_brand_name=brand_match.brand.name if brand_match else "",
                    beer_product=brand_match.product if brand_match else None,
                    beer_product_key=(
                        brand_match.product.key if brand_match and brand_match.product else ""
                    ),
                    beer_product_name=(
                        brand_match.product.name if brand_match and brand_match.product else ""
                    ),
                    price_czk=beer.get("price_czk"),
                    volume_ml=beer.get("volume_ml"),
                )
                if flags.hard_limited:
                    # The daily hard cap is an anti-abuse/fairness limit, not a
                    # private-diary one. Persist the entry as suspect so the
                    # released client's offline queue can drop it as delivered
                    # (201) without losing the record, while every public side
                    # effect stays off: no XP, no community menu merge, no
                    # shared party evening.
                    logger.warning(
                        "daily drink hard cap reached; private diary entry preserved as suspect",
                        extra={
                            "event": "drink_daily_hard_cap_preserved",
                            "observability": {"drink_count": flags.daily_count},
                        },
                    )
                    DrinkLog.objects.create(
                        **row_kwargs,
                        party_evening=None,
                        drank_at=flags.drank_at,
                        is_suspect=True,
                        suspect_reason=_DAILY_HARD_CAP_REASON,
                    )
                    return Response(
                        {
                            "accepted": True,
                            "duplicate": False,
                            "limited": True,
                            "cache_key": cache_key,
                            "place_context": data["place_context"],
                            "serving_type": beer["serving_type"],
                            "menu_updated": False,
                            "pivar": _pivar_envelope(account, 0),
                        },
                        status=status.HTTP_201_CREATED,
                    )

                xp_awarded = _drink_pivar_award(
                    account=account,
                    drank_at=flags.drank_at,
                    is_suspect=flags.is_suspect,
                    drink_type=drink_type,
                    cache_key=cache_key,
                    beer_brand=beer_brand,
                    place_context=data["place_context"],
                )
                drink = DrinkLog.objects.create(
                    **row_kwargs,
                    party_evening=(
                        _locked_party_evening_for_entry(
                            account,
                            data.get("party_code"),
                            occurred_at=flags.drank_at,
                        )
                        if account.share_drinks_with_parta
                        else None
                    ),
                    drank_at=flags.drank_at,
                    is_suspect=flags.is_suspect,
                    suspect_reason=flags.suspect_reason,
                    xp_awarded=xp_awarded,
                )
                record_xp_event(
                    account.pk,
                    reason=XpEvent.Reason.DRINK,
                    amount=xp_awarded,
                    cache_key=cache_key,
                    pub_name=row_kwargs["name"] if is_pub else "",
                )
                pivar_xp = _increment_pivar_xp(account, xp_awarded)
                pivar = {
                    **pivar_snapshot(pivar_xp),
                    "xp_awarded": xp_awarded,
                }

                menu_updated = False
                # Values beyond the released public-menu contract stay private.
                if (
                    may_publish and is_pub and is_beer
                    and not _added_after_its_day(flags.drank_at, drink.created_at)
                    and beer.get("price_czk") is not None
                    and len(beer["name"]) <= 80
                    and beer.get("volume_ml") in ALLOWED_BEER_VOLUMES_ML
                ):
                    menu_updated = self._merge_into_community(
                        cache_key,
                        {
                            **data,
                            "name": identity.name,
                            "lat": identity.lat,
                            "lng": identity.lng,
                            "city": identity.city,
                            "external_id": identity.external_id,
                        },
                        beer,
                        account=account,
                        match_cache=match_cache,
                    )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "drinks: unexpected error logging drink for cache key %s: %s",
                cache_key,
                exc,
                exc_info=True,
            )
            return _internal_error()

        return Response(
            {
                "accepted": True,
                "duplicate": False,
                "limited": False,
                "cache_key": cache_key,
                "place_context": data["place_context"],
                "serving_type": beer["serving_type"],
                "menu_updated": menu_updated,
                "pivar": pivar,
            },
            status=status.HTTP_201_CREATED,
        )

    def patch(self, request: Request, client_id) -> Response:
        match_cache = BeerCatalogMatchCache()
        serializer = DrinkUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        update = serializer.validated_data
        identity = _resolve_pub_input(update) if "name" in update else None
        may_publish = ugc_may_publish(request)
        try:
            with transaction.atomic():
                account = (
                    Account.objects.select_for_update()
                    .filter(pk=request.user.pk, status=Account.Status.ACTIVE)
                    .first()
                )
                if account is None:
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                drink = (
                    DrinkLog.objects.select_for_update()
                    .filter(account=account, client_id=client_id)
                    .first()
                )
                if drink is None:
                    return Response({"updated": False}, status=status.HTTP_200_OK)
                if identity is not None and drink.place_context != DrinkLog.PlaceContext.PUB:
                    return Response(
                        {
                            field: ["This field must not be provided outside a pub."]
                            for field in DRINK_PUB_MOVE_FIELDS
                            if field in update
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                old_cache_key = drink.cache_key
                old_drink_type = drink.drink_type
                was_suspect = drink.is_suspect
                was_added_after_its_day = _added_after_its_day(drink.drank_at, drink.created_at)
                old_index_inputs = _drink_index_inputs(drink)
                beer_name = update.get("beer_name", drink.beer_name)
                drink_type = update.get("drink_type", drink.drink_type)
                volume_ml = shot_volume(drink_type, update.get("volume_ml", drink.volume_ml))

                brand_match = (
                    match_beer(beer_name, match_cache=match_cache)
                    if drink_type == DrinkLog.DrinkType.BEER
                    else None
                )

                old_brand_key = drink.beer_brand_key
                old_product_key = drink.beer_product_key

                drink.beer_name = beer_name
                drink.drink_type = drink_type
                drink.price_czk = update.get("price_czk", drink.price_czk)
                drink.volume_ml = volume_ml
                drink.serving_type = update.get("serving_type", drink.serving_type)
                drink.beer_brand = brand_match.brand if brand_match else None
                drink.beer_brand_key = brand_match.brand.key if brand_match else ""
                drink.beer_brand_name = brand_match.brand.name if brand_match else ""
                drink.beer_product = brand_match.product if brand_match else None
                drink.beer_product_key = (
                    brand_match.product.key if brand_match and brand_match.product else ""
                )
                drink.beer_product_name = (
                    brand_match.product.name if brand_match and brand_match.product else ""
                )
                if identity is not None:
                    drink.cache_key = identity.cache_key
                    drink.name = update["name"]
                    drink.lat = update["lat"]
                    drink.lng = update["lng"]
                    drink.city = update.get("city") or ""
                    drink.external_id = update.get("external_id") or ""
                if "drank_at" in update:
                    _retime_drink(account, drink, update["drank_at"])
                drink.save(
                    update_fields=[
                        "beer_name",
                        "drink_type",
                        "price_czk",
                        "volume_ml",
                        "serving_type",
                        "beer_brand",
                        "beer_brand_key",
                        "beer_brand_name",
                        "beer_product",
                        "beer_product_key",
                        "beer_product_name",
                        "cache_key",
                        "name",
                        "lat",
                        "lng",
                        "city",
                        "external_id",
                        "drank_at",
                        "is_suspect",
                        "suspect_reason",
                        "party_evening",
                    ]
                )

                if (
                    may_publish
                    and drink.place_context == DrinkLog.PlaceContext.PUB
                    and (
                        old_drink_type == DrinkLog.DrinkType.BEER
                        or drink.drink_type == DrinkLog.DrinkType.BEER
                    )
                    and _drink_index_inputs(drink) != old_index_inputs
                ):
                    pub_source = identity if identity is not None else drink
                    self._refresh_drink_brand_indexes_after_patch(
                        drink=drink,
                        old_cache_key=old_cache_key,
                        old_brand_key="" if was_suspect else old_brand_key,
                        old_product_key="" if was_suspect else old_product_key,
                        pub={
                            field: getattr(pub_source, field)
                            for field in ("name", "lat", "lng", "city", "external_id")
                        },
                        account=account,
                        match_cache=match_cache,
                        upsert_new=(
                            not drink.is_suspect
                            and not was_added_after_its_day
                            and drink.drink_type == DrinkLog.DrinkType.BEER
                            and drink.price_czk is not None
                            and drink.volume_ml in ALLOWED_BEER_VOLUMES_ML
                            and len(drink.beer_name) <= 80
                        ),
                    )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "drinks: unexpected error updating drink (%s)",
                type(exc).__name__,
            )
            return _internal_error()

        return Response({"updated": True}, status=status.HTTP_200_OK)

    def delete(self, request: Request, client_id) -> Response:
        # Idempotent delete of the per-user drink. The account filter means a
        # client_id belonging to another account (or never logged, or already
        # deleted) simply matches nothing → deleted: false, never a hard 404,
        # so the client's offline delete queue can retry safely. The community
        # menu (PubCommunityData) is deliberately left untouched — the price was
        # real community data and stays. Pivař XP is a monotonic lifetime score
        # and is deliberately not rolled back here; hard daily caps bound abuse.
        return _idempotent_delete_with_tombstone(
            DrinkLog.objects.filter(account=request.user, client_id=client_id),
            account=request.user,
            resource=OfflineMutationTombstone.Resource.DRINK,
            scope="drinks",
            key_label="drink",
            key_value=client_id,
        )

    @staticmethod
    def _merge_into_community(
        cache_key: str,
        data: dict,
        beer: dict,
        account: Account,
        *,
        match_cache: BeerCatalogMatchCache | None = None,
    ) -> bool:
        """Merge the drunk beer into PubCommunityData.beers for ``cache_key``.

        Returns whether the community menu was changed. NEVER touches hours.

        Two cases:
          * No row for this pub in the cell → create one holding just this beer
            (mirrors how PubCommunityView seeds a row), menu_updated = True.
          * The pub's row exists → merge the beer (update price of a same
            name+volume entry, else append if room).
        Rows of other businesses in the same ~38 m cell are never touched.
        """
        now = dj_timezone.now()
        row, created = _community_row_for_update(
            cache_key,
            data["name"],
            create_with={
                "name": data["name"],
                "lat": data["lat"],
                "lng": data["lng"],
                "city": data.get("city") or None,
                "external_id": data.get("external_id") or None,
                "account": account,
                "beers": [
                    {
                        "name": beer["name"],
                        "price_czk": beer["price_czk"],
                        "volume_ml": beer.get("volume_ml"),
                    }
                ],
                "beers_updated_at": now,
            },
        )
        if created:
            upsert_pub_beer_brand(
                cache_key=cache_key,
                data=data,
                beer=beer,
                source=PubBeerBrand.Source.DRINK,
                account=account,
                match_cache=match_cache,
            )
            _upsert_price_index_from_row(
                row,
                observed_at=now,
                source=PubPriceIndex.Source.DRINK,
            )
            return True

        beers = list(row.beers or [])
        changed = _merge_drink_into_menu(beers, beer)
        if changed:
            row.beers = beers
            restored_identity = beer_menu_identity(beer)
            historical_beers = [
                historical
                for historical in row.historical_beers or []
                if beer_menu_identity(historical) != restored_identity
            ]
            row.historical_beers = historical_beers
            row.beers_updated_at = now
            # Refresh the most-recent-contributor pointer; never touch hours.
            row.account = account
            row.save(
                update_fields=[
                    "beers",
                    "historical_beers",
                    "beers_updated_at",
                    "account",
                    "updated_at",
                ]
            )
        upsert_pub_beer_brand(
            cache_key=cache_key,
            data=data,
            beer=beer,
            source=PubBeerBrand.Source.DRINK,
            account=account,
            match_cache=match_cache,
        )
        if changed:
            _upsert_price_index_from_row(
                row,
                observed_at=now,
                source=PubPriceIndex.Source.DRINK,
            )
        return changed

    @staticmethod
    def _community_has_signal(
        cache_key: str,
        *,
        brand_key: str | None = None,
        product_key: str | None = None,
        match_cache: BeerCatalogMatchCache | None = None,
    ) -> bool:
        """True if a community menu in the cell names a beer matching the supplied
        brand_key or product_key (exactly one is passed by callers). The beer
        indexes it guards are kept per cell."""
        menus = PubCommunityData.objects.filter(cache_key=cache_key).values_list("beers", flat=True)
        for beer in (beer for beers in menus for beer in beers or []):
            match = match_beer(str(beer.get("name") or ""), match_cache=match_cache)
            if match is None:
                continue
            if brand_key is not None and match.brand.key == brand_key:
                return True
            if (
                product_key is not None
                and match.product is not None
                and match.product.key == product_key
            ):
                return True
        return False

    @staticmethod
    def _refresh_drink_brand_indexes_after_patch(
        *,
        drink: DrinkLog,
        old_cache_key: str | None,
        old_brand_key: str,
        old_product_key: str,
        pub: dict,
        account: Account,
        match_cache: BeerCatalogMatchCache | None = None,
        upsert_new: bool = True,
    ) -> None:
        beer = {
            "name": drink.beer_name,
            "price_czk": drink.price_czk,
            "volume_ml": drink.volume_ml,
        }
        if upsert_new:
            upsert_pub_beer_brand(
                cache_key=drink.cache_key,
                data=pub,
                beer=beer,
                source=PubBeerBrand.Source.DRINK,
                account=account,
                match_cache=match_cache,
            )

        left_old_signal = old_cache_key != drink.cache_key or drink.is_suspect
        if old_brand_key and (left_old_signal or old_brand_key != drink.beer_brand_key):
            has_other_drink = DrinkLog.objects.filter(
                cache_key=old_cache_key,
                beer_brand_key=old_brand_key,
                is_suspect=False,
            ).exists()
            if not has_other_drink and not DrinksView._community_has_signal(
                old_cache_key,
                brand_key=old_brand_key,
                match_cache=match_cache,
            ):
                PubBeerBrand.objects.filter(
                    cache_key=old_cache_key,
                    brand_key=old_brand_key,
                    active=True,
                ).update(active=False, last_seen_at=dj_timezone.now())

        if old_product_key and (left_old_signal or old_product_key != drink.beer_product_key):
            has_other_product = DrinkLog.objects.filter(
                cache_key=old_cache_key,
                beer_product_key=old_product_key,
                is_suspect=False,
            ).exists()
            if not has_other_product and not DrinksView._community_has_signal(
                old_cache_key,
                product_key=old_product_key,
                match_cache=match_cache,
            ):
                PubBeerProduct.objects.filter(
                    cache_key=old_cache_key,
                    product_key=old_product_key,
                    active=True,
                ).update(active=False, last_seen_at=dj_timezone.now())


class FeedbackView(APIView):
    """
    POST /v1/feedback

    Save in-app feedback / a bug report from the mobile app. Keyed by
    (account, client_id): the client generates a UUID per submission and re-POSTs
    it verbatim on offline retries, so the same client_id updates the existing row
    instead of duplicating it. Returns 201 when created, 200 when an existing row
    was updated. Throttled per-IP (scope "feedback").
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    # JSON keeps released clients compatible; multipart adds one optional image.
    parser_classes = [JSONParser, MultiPartParser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "feedback"

    def post(self, request: Request) -> Response:
        uploads = [
            upload
            for _field_name, field_uploads in request.FILES.lists()
            for upload in field_uploads
        ]
        if len(uploads) > 1:
            return Response(
                {"detail": gettext("Přidej nejvýš jednu fotku."), "code": "attachment_count"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = FeedbackRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        upload = request.FILES.get("attachment")
        if uploads and upload is None:
            return Response(
                {"detail": gettext("Neznámý typ přílohy."), "code": "attachment_invalid"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # An offline retry that reached the DB before the response was lost must
        # not decode/write the same image again (or leave a suffixed orphan).
        existing = FeedbackReport.objects.filter(
            account=request.user, client_id=data["client_id"]
        ).first()
        processed_attachment = None
        if upload is not None and not (existing and existing.attachment):
            try:
                processed_attachment = process_feedback_attachment(upload)
            except FeedbackAttachmentError as exc:
                return _coded_error(exc)

        try:
            report, created = FeedbackReport.objects.update_or_create(
                account=request.user,
                client_id=data["client_id"],
                defaults={
                    "category": data["category"],
                    "message": data["message"],
                    "contact_type": data.get("contact_type") or "",
                    "contact": data.get("contact") or "",
                    "app_version": data.get("app_version") or "",
                    "platform": data.get("platform") or "",
                    "os_version": data.get("os_version") or "",
                },
            )

            if processed_attachment is not None and not report.attachment:
                report.attachment.save("attachment.webp", processed_attachment, save=False)
                report.attachment_url = request.build_absolute_uri(report.attachment.url)
                try:
                    report.save(update_fields=["attachment", "attachment_url", "updated_at"])
                except Exception:
                    report.attachment.delete(save=False)
                    raise
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "feedback: unexpected error saving feedback %r: %s",
                data.get("client_id"),
                exc,
                exc_info=True,
            )
            return _internal_error()

        return Response(
            FeedbackReportSerializer(report).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


def _content_report_target(public_id: uuid.UUID) -> Account | None:
    """Resolve a current or retired public identity without exposing aliases."""

    target = Account.objects.filter(
        public_id=public_id,
        status=Account.Status.ACTIVE,
    ).first()
    if target is not None:
        return target
    return (
        Account.objects.filter(
            identity_aliases__public_id=public_id,
            status=Account.Status.ACTIVE,
        )
        .order_by("pk")
        .first()
    )


def _lock_content_report_accounts(account_ids: set[int]) -> dict[int, Account]:
    """Own both report identities before persisting either Account FK."""

    return {
        account.pk: account
        for account in Account.objects.select_for_update()
        .filter(pk__in=account_ids)
        .order_by("pk")
    }


def _content_report_auth_retry() -> Response:
    return Response(
        {"detail": gettext("Účet se mezitím změnil. Zkus nahlášení znovu."), "code": "auth"},
        status=status.HTTP_409_CONFLICT,
    )


class ContentReportView(APIView):
    """
    POST /v1/content-reports

    Save a report for inappropriate public profile content. The report captures a
    small target snapshot so moderation still has context if the user changes
    their nickname/avatar before the admin reviews it.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "feedback"

    def post(self, request: Request) -> Response:
        serializer = ContentReportRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        target = _content_report_target(data["target_account_id"])
        if target is None:
            if data.get("photo_id") is not None:
                return _photo_not_found()
            if data.get("night_id") is not None:
                return Response(
                    {"detail": "Night not found.", "code": "night_not_found"},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if data.get("comment_id") is not None:
                return Response(
                    {"detail": "Comment not found.", "code": "comment_not_found"},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if data.get("checkin_id") is not None:
                return _checkin_not_found()
            if data.get("message_id") is not None:
                return _message_not_found()
            return Response(
                {"detail": "Profile not found.", "code": "profile_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        with transaction.atomic():
            locked_accounts = _lock_content_report_accounts({request.user.pk, target.pk})
            reporter = locked_accounts.get(request.user.pk)
            target = locked_accounts.get(target.pk)
            if reporter is None or reporter.status != Account.Status.ACTIVE:
                return _content_report_auth_retry()
            if target is None:
                return _content_report_auth_retry()
            canonical_target = _content_report_target(data["target_account_id"])
            if canonical_target is None or canonical_target.pk != target.pk:
                return _content_report_auth_retry()
            if target.status != Account.Status.ACTIVE:
                return Response(
                    {"detail": "Profile not found.", "code": "profile_not_found"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            # Additive (photo diary): a report may point at a specific beer photo.
            # The photo must belong to the reported account, and the reporter must
            # actually be able to SEE it — either through a contest entry (any
            # round; entering makes a photo visible to every contest viewer) or
            # through friends visibility + an ACCEPTED friendship. That check IS
            # the authorization: a contest photo of a non-public profile must stay
            # reportable, so the profile gate below is skipped for photo reports.
            photo = None
            if data.get("photo_id") is not None:
                photo = (
                    BeerPhoto.objects.select_related("account")
                    .filter(public_id=data["photo_id"])
                    .first()
                )
                photo_visible = (
                    photo is not None
                    and photo.account_id == target.pk
                    and (
                        photo.contest_entries.exists()
                        or (
                            photo.visibility in BEER_PHOTO_SHARED_VISIBILITIES
                            and Friendship.objects.filter(
                                Q(requester=reporter, recipient=target)
                                | Q(requester=target, recipient=reporter),
                                status=Friendship.Status.ACCEPTED,
                            ).exists()
                        )
                    )
                )
                if not photo_visible:
                    return _photo_not_found()

            # Additive (Výčep): a report can target the exact published night the
            # reporter saw. Ownership and feed visibility are checked together so
            # the field cannot be used to probe removed or otherwise hidden nights.
            night = None
            if data.get("night_id") is not None:
                night = (
                    PublishedNight.objects.select_related("account")
                    .filter(public_id=data["night_id"])
                    .first()
                )
                night_visible = (
                    night is not None
                    and night.account_id == target.pk
                    and _published_night_visible_to(night, reporter)
                )
                if not night_visible:
                    return Response(
                        {"detail": "Night not found.", "code": "night_not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )

            # Additive (moderation): a report can target one specific night
            # comment. The same contract as the comment list applies: the parent
            # night must be visible to the reporter, and the comment itself must
            # not be soft-removed, belong to the reported (active) account and be
            # written by someone the reporter is not blocked from seeing.
            comment = None
            if data.get("comment_id") is not None:
                comment = (
                    PublishedNightComment.objects.select_related(
                        "account", "night", "night__account"
                    )
                    .filter(public_id=data["comment_id"])
                    .first()
                )
                blocked_from_reporter = _blocked_account_ids(reporter)
                comment_visible = (
                    comment is not None
                    and not comment.is_removed
                    and comment.account_id == target.pk
                    and target.pk not in blocked_from_reporter
                    and _published_night_visible_to(comment.night, reporter)
                )
                if not comment_visible:
                    return Response(
                        {"detail": "Comment not found.", "code": "comment_not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )

            # Additive (Piva tab): a review is reportable by whoever can see it,
            # a public one by anyone, a party one by the author's friends.
            checkin = None
            if data.get("checkin_id") is not None:
                checkin = (
                    BeerCheckIn.objects.select_related("account")
                    .filter(public_id=data["checkin_id"], account=target)
                    .first()
                )
                checkin_visible = (
                    checkin is not None
                    and target.pk not in _blocked_account_ids(reporter)
                    and (
                        checkin.visibility == BeerCheckIn.Visibility.PUBLIC
                        or (
                            checkin.visibility == BeerCheckIn.Visibility.FRIENDS
                            and target.pk in _accepted_friend_ids(reporter)
                        )
                    )
                )
                if not checkin_visible:
                    return _checkin_not_found()

            # Additive (Domluva): people invited to one ping read each other's messages
            # without being friends, so seeing the message is what allows the report.
            message = None
            if data.get("message_id") is not None:
                from .parta_views import _can_see

                message = (
                    FriendActivityMessage.objects.select_related("activity__account")
                    .filter(public_id=data["message_id"], account=target, is_removed=False)
                    .first()
                )
                if (
                    message is None
                    or target.pk in _blocked_account_ids(reporter)
                    or not _can_see(message.activity, reporter)
                ):
                    return _message_not_found()

            # A profile the reporter can actually see can be reported: a public
            # profile, or a non-public one they share a friendship with. "Share a
            # friendship" includes a still-pending request in either direction, not
            # just accepted ones: the friends dashboard shows the requester's profile
            # in its incoming/outgoing request lists, so an abusive private account
            # that has only sent a request must stay reportable.
            can_report = (
                photo is not None
                or night is not None
                or comment is not None
                or checkin is not None
                or message is not None
                or target.is_public
                or Friendship.objects.filter(
                    Q(requester=reporter, recipient=target)
                    | Q(requester=target, recipient=reporter),
                    status__in=(Friendship.Status.ACCEPTED, Friendship.Status.PENDING),
                ).exists()
            )
            if not can_report:
                return Response(
                    {"detail": "Profile not found.", "code": "profile_not_found"},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if target.pk == reporter.pk:
                return Response(
                    {"detail": gettext("Nelze nahlásit vlastní profil."), "code": "self_report"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            snapshot = {
                "id": str(target.public_id),
                "nickname": target.nickname,
                "display_name": target.display_name,
                "has_avatar": bool(target.avatar),
                "is_public": target.is_public,
            }
            if photo is not None:
                # Snapshot the reported photo so moderation keeps context even if
                # the user deletes it before the admin reviews the report.
                try:
                    photo_url = request.build_absolute_uri(photo.image.url)
                except ValueError, AttributeError:
                    photo_url = None
                snapshot["photo_id"] = str(photo.public_id)
                snapshot["photo_url"] = photo_url
                snapshot["photo_caption"] = photo.caption
            if comment is not None:
                # Snapshot the reported comment so moderation keeps the exact body
                # and author context even if it is deleted before review.
                snapshot["comment_id"] = str(comment.public_id)
                snapshot["comment"] = {
                    "body": comment.body,
                    "author": {
                        "id": str(comment.account.public_id),
                        "nickname": comment.account.nickname,
                        "display_name": comment.account.display_name,
                    },
                }
                night = comment.night
            if message is not None:
                snapshot["message_id"] = str(message.public_id)
                snapshot["message"] = {"body": message.body, "place": message.activity.name}
            if checkin is not None:
                snapshot["checkin_id"] = str(checkin.public_id)
                snapshot["checkin"] = {
                    "beer_name": checkin.beer_name,
                    "rating": float(checkin.rating) if checkin.rating is not None else None,
                    "tags": checkin.tags,
                    "note": checkin.note,
                    "pub_name": checkin.pub_name,
                    "visibility": checkin.visibility,
                }
            if night is not None:
                # Keep enough immutable context for moderation if the author later
                # unpublishes or edits the night. No raw location or price data is
                # present on PublishedNight in the first place.
                snapshot["night_id"] = str(night.public_id)
                snapshot["night"] = {
                    "drinking_day": night.drinking_day.isoformat(),
                    "started_at": night.started_at.isoformat(),
                    "ended_at": night.ended_at.isoformat(),
                    "beer_count": night.beer_count,
                    "wine_count": night.wine_count,
                    "soft_drink_count": night.soft_drink_count,
                    "shot_count": night.shot_count,
                    "pub_names": night.pub_names,
                    "city": night.city,
                    "duration_minutes": night.duration_minutes,
                    "visibility": night.visibility,
                }
            report = ContentReport.objects.create(
                reporter=reporter,
                target_account=target,
                reason=data["reason"],
                comment=data.get("comment") or "",
                target_snapshot=snapshot,
            )
        return Response(ContentReportSerializer(report).data, status=status.HTTP_201_CREATED)


def _message_not_found() -> Response:
    return Response(
        {"detail": "Message not found.", "code": "message_not_found"},
        status=status.HTTP_404_NOT_FOUND,
    )


def _checkin_not_found() -> Response:
    return Response(
        {"detail": "Review not found.", "code": "checkin_not_found"},
        status=status.HTTP_404_NOT_FOUND,
    )


def _rating_item(rating: PubRating) -> dict:
    """Serialize one PubRating to the wire shape the mobile app expects.

    An empty verdict ("") is exposed as null, and updated_at is the client's
    last-write-wins timestamp (client_updated_at), not the server's updated_at.
    """
    return {
        "cache_key": rating.cache_key,
        "name": rating.name,
        "lat": rating.lat,
        "lng": rating.lng,
        "external_id": rating.external_id,
        "verdict": rating.verdict or None,
        "tag": rating.tag,
        "note": rating.note,
        "stars": rating.stars,
        "tags": rating.tags if isinstance(rating.tags, list) else [],
        "updated_at": rating.client_updated_at.isoformat(),
    }


def _removal_item(tombstone) -> dict:
    """Serialize one removal marker: the key and the client time of removal."""
    return {
        "cache_key": tombstone.cache_key,
        "updated_at": tombstone.client_updated_at.isoformat(),
    }


class PubRatingView(APIView):
    """
    PUT    /v1/pub-ratings            → upsert one private rating
    GET    /v1/pub-ratings            → list all ratings of the account
    DELETE /v1/pub-ratings/<cache_key> → idempotent delete by geohash-8 key

    Two-way sync of a user's private per-pub ratings (thumbs verdict + optional
    tag + free-text note), keyed by the geohash-8 ``cache_key`` computed
    server-side from lat/lng. Conflict resolution is LAST-WRITE-WINS on the
    client's ``updated_at``: a PUT older than the stored client_updated_at is
    ignored (``applied: false``). ``stars`` and ``tags`` left out of the body keep
    the stored values, because released apps never send them. An empty rating
    (no verdict, tag, note, stars or tags after that merge) deletes any existing
    row and records a PubRatingTombstone, so an older copy
    pushed later by another device cannot bring the rating back. GET returns
    every rating so a fresh install can restore, plus ``removed`` so other
    devices can drop their stale copies. Throttled per-IP (scope "pub_ratings").
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pub_ratings"

    def get(self, request: Request) -> Response:
        try:
            ratings, page = _optional_snapshot_page(
                request,
                PubRating.objects.filter(account=request.user),
            )
            items = [_rating_item(rating) for rating in ratings]
            removed = [
                _removal_item(tombstone)
                for tombstone in PubRatingTombstone.objects.filter(account=request.user)
            ]
        except ValueError:
            return Response({"detail": "Invalid pagination."}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001
            logger.error("pub-ratings: unexpected error listing ratings: %s", exc, exc_info=True)
            return _internal_error()
        return Response({"ratings": items, "removed": removed, **page}, status=status.HTTP_200_OK)

    def put(self, request: Request) -> Response:
        serializer = PubRatingRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        identity = _resolve_pub_input(data)
        cache_key = identity.cache_key
        # Normalise the optional signal fields to "" (the model's blank default).
        verdict = data.get("verdict") or ""
        tag = (data.get("tag") or "").strip()
        note = (data.get("note") or "").strip()
        updated_at = bounded_client_time(data["updated_at"])

        try:
            with transaction.atomic():
                # With no row yet there is nothing to lock, so a parallel save and
                # removal could insert both a rating and a tombstone. Serializing
                # the account's rating writes keeps exactly one of them.
                Account.objects.select_for_update().filter(pk=request.user.pk).first()
                existing = (
                    PubRating.objects.select_for_update()
                    .filter(account=request.user, cache_key=cache_key)
                    .first()
                )
                # Last-write-wins: a stale write (older than what we already have)
                # is ignored — return the existing row with applied: false.
                if existing is not None and existing.client_updated_at > updated_at:
                    body = _rating_item(existing)
                    body["applied"] = False
                    return Response(body, status=status.HTTP_200_OK)
                # A removal at the same time or later wins even though the row is
                # gone, so an older copy from another device stays removed.
                tombstone = (
                    PubRatingTombstone.objects.select_for_update()
                    .filter(account=request.user, cache_key=cache_key)
                    .first()
                )
                if tombstone is not None and tombstone.client_updated_at >= updated_at:
                    return Response(
                        {**_removal_item(tombstone), "applied": False},
                        status=status.HTTP_200_OK,
                    )

                stars = data.get("stars", existing.stars if existing is not None else None)
                tags = data.get("tags", existing.tags if existing is not None else [])
                # No signal at all → this is a clear/delete, guarded by the same
                # last-write-wins timestamp as normal upserts.
                if not verdict and not tag and not note and not stars and not tags:
                    if existing is not None:
                        existing.delete()
                    PubRatingTombstone.objects.update_or_create(
                        account=request.user,
                        cache_key=cache_key,
                        defaults={"client_updated_at": updated_at},
                    )
                    return Response(
                        {"deleted": existing is not None, "applied": True},
                        status=status.HTTP_200_OK,
                    )

                if tombstone is not None:
                    tombstone.delete()
                rating, _ = PubRating.objects.update_or_create(
                    account=request.user,
                    cache_key=cache_key,
                    defaults={
                        "name": data.get("name") or (existing.name if existing else ""),
                        "lat": data["lat"],
                        "lng": data["lng"],
                        "external_id": data.get("external_id") or "",
                        "verdict": verdict,
                        "tag": tag,
                        "note": note,
                        "stars": stars,
                        "tags": tags,
                        "client_updated_at": updated_at,
                    },
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-ratings: unexpected error saving rating for cache key %s: %s",
                cache_key,
                exc,
                exc_info=True,
            )
            return _internal_error()

        body = _rating_item(rating)
        body["applied"] = True
        return Response(body, status=status.HTTP_200_OK)

    def delete(self, request: Request, cache_key: str) -> Response:
        # Idempotent delete: the account filter means a cache_key belonging to
        # another account (or never rated, or already deleted) matches nothing →
        # deleted: false, never a hard 404, so the client can retry safely.
        # Released apps remove with an empty PUT instead. DELETE has no client
        # time, so its tombstone blocks only the removed copy and older ones.
        try:
            with transaction.atomic():
                Account.objects.select_for_update().filter(pk=request.user.pk).first()
                rating = (
                    PubRating.objects.select_for_update()
                    .filter(account=request.user, cache_key=cache_key)
                    .first()
                )
                if rating is not None:
                    rating.delete()
                    PubRatingTombstone.objects.update_or_create(
                        account=request.user,
                        cache_key=cache_key,
                        defaults={"client_updated_at": rating.client_updated_at},
                    )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-ratings: unexpected error deleting rating (%s)", type(exc).__name__
            )
            return _internal_error()
        return Response({"deleted": rating is not None}, status=status.HTTP_200_OK)


def _favorite_item(favorite: PubFavorite) -> dict:
    """Serialize one PubFavorite; updated_at is the client's LWW timestamp in UTC."""
    return {
        "cache_key": favorite.cache_key,
        "name": favorite.name,
        "lat": favorite.lat,
        "lng": favorite.lng,
        "external_id": favorite.external_id,
        "updated_at": favorite.client_updated_at.astimezone(UTC).isoformat(),
    }


class _PubMarkView(APIView):
    """
    Shared sync of a private per-pub mark: the favourite heart and the visited tick.

    Same sync semantics as PubRatingView, except ``cache_key`` is the plain
    geohash-8 of the submitted lat/lng: no alias resolution, so the key always
    matches the one the app stores. Conflict resolution is LAST-WRITE-WINS on
    the client's ``updated_at``: a PUT older than the stored one is ignored
    (``applied: false``). The flag set to false removes the row under the same
    LWW guard and records a tombstone, like an empty rating does. GET lists
    those removals in ``removed``.

    Saving a NEW mark beyond the account cap returns 409. The app's offline
    queues drop 400/422 forever but keep and retry 409, so an over-cap save is
    never silently lost: it goes through once the user frees a slot. Updates
    and removals are never capped.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]

    model: type[PubFavorite] | type[PubVisitedMark]
    tombstone_model: type[PubFavoriteTombstone] | type[PubVisitedMarkTombstone]
    request_serializer: type[PubInputSerializer]
    flag: str
    list_key: str
    log_name: str

    def _cap(self) -> int:
        raise NotImplementedError

    def _limit_detail(self, cap: int) -> str:
        raise NotImplementedError

    def _item(self, mark) -> dict:
        return _favorite_item(mark)

    def _fields(self, data: dict) -> dict:
        return {
            "name": data.get("name") or "",
            "lat": data["lat"],
            "lng": data["lng"],
            "external_id": data.get("external_id") or "",
        }

    def get(self, request: Request) -> Response:
        try:
            marks, page = _optional_snapshot_page(
                request,
                self.model.objects.filter(account=request.user),
            )
            items = [self._item(mark) for mark in marks]
            removed = [
                _removal_item(tombstone)
                for tombstone in self.tombstone_model.objects.filter(account=request.user)
            ]
        except ValueError:
            return Response({"detail": "Invalid pagination."}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "%s: unexpected error listing marks (%s)",
                self.log_name,
                type(exc).__name__,
            )
            return _internal_error()
        return Response(
            {self.list_key: items, "removed": removed, **page}, status=status.HTTP_200_OK
        )

    def put(self, request: Request) -> Response:
        serializer = self.request_serializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        # Keyed by the submitted cell, never by a merged canonical pub: the app
        # stores geohash8(lat, lng) and removes by it, so an alias rewrite would
        # leave a mark it can never take back. Marks feed no aggregate.
        cache_key = geohash8(data["lat"], data["lng"])
        updated_at = bounded_client_time(data["updated_at"])
        cap = self._cap()

        try:
            with transaction.atomic():
                # With no row yet there is nothing to lock, so a parallel save and
                # removal could insert both a mark and a tombstone. Serializing
                # the account's mark writes keeps exactly one of them.
                Account.objects.select_for_update().filter(pk=request.user.pk).first()
                existing = (
                    self.model.objects.select_for_update()
                    .filter(account=request.user, cache_key=cache_key)
                    .first()
                )
                if existing is not None and existing.client_updated_at > updated_at:
                    body = self._item(existing)
                    body["applied"] = False
                    return Response(body, status=status.HTTP_200_OK)
                tombstone = (
                    self.tombstone_model.objects.select_for_update()
                    .filter(account=request.user, cache_key=cache_key)
                    .first()
                )
                if tombstone is not None and tombstone.client_updated_at >= updated_at:
                    return Response(
                        {**_removal_item(tombstone), "applied": False},
                        status=status.HTTP_200_OK,
                    )

                if not data[self.flag]:
                    if existing is not None:
                        existing.delete()
                    self.tombstone_model.objects.update_or_create(
                        account=request.user,
                        cache_key=cache_key,
                        defaults={"client_updated_at": updated_at},
                    )
                    return Response(
                        {"deleted": existing is not None, "applied": True},
                        status=status.HTTP_200_OK,
                    )

                if (
                    existing is None
                    and self.model.objects.filter(account=request.user).count() >= cap
                ):
                    return Response(
                        {
                            "detail": self._limit_detail(cap),
                            "code": f"{self.list_key}_limit",
                            "limit": cap,
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

                if tombstone is not None:
                    tombstone.delete()
                fields = {**self._fields(data), "client_updated_at": updated_at}
                mark = existing
                if mark is None:
                    try:
                        with transaction.atomic():
                            mark = self.model.objects.create(
                                account=request.user, cache_key=cache_key, **fields
                            )
                    except IntegrityError:
                        # Another device saved the same pub first; no row was
                        # there to lock, so compare against its write now.
                        mark = self.model.objects.select_for_update().get(
                            account=request.user, cache_key=cache_key
                        )
                        if mark.client_updated_at > updated_at:
                            body = self._item(mark)
                            body["applied"] = False
                            return Response(body, status=status.HTTP_200_OK)
                        for name, value in fields.items():
                            setattr(mark, name, value)
                        mark.save()
                else:
                    for name, value in fields.items():
                        setattr(mark, name, value)
                    mark.save()
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "%s: unexpected error saving mark (%s)",
                self.log_name,
                type(exc).__name__,
            )
            return _internal_error()

        body = self._item(mark)
        body["applied"] = True
        return Response(body, status=status.HTTP_200_OK)

    def delete(self, request: Request, cache_key: str) -> Response:
        # A foreign / unknown / already-deleted key matches nothing → deleted:
        # false, never 404, so a queued delete can be retried safely. Without a
        # client time the tombstone blocks only the removed copy and older ones.
        try:
            with transaction.atomic():
                Account.objects.select_for_update().filter(pk=request.user.pk).first()
                mark = (
                    self.model.objects.select_for_update()
                    .filter(account=request.user, cache_key=cache_key)
                    .first()
                )
                if mark is not None:
                    mark.delete()
                    self.tombstone_model.objects.update_or_create(
                        account=request.user,
                        cache_key=cache_key,
                        defaults={"client_updated_at": mark.client_updated_at},
                    )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "%s: unexpected error deleting mark (%s)", self.log_name, type(exc).__name__
            )
            return _internal_error()
        return Response({"deleted": mark is not None}, status=status.HTTP_200_OK)


class PubFavoriteView(_PubMarkView):
    """
    PUT    /v1/pub-favorites             → save (or remove) one private favourite
    GET    /v1/pub-favorites             → list all favourites of the account
    DELETE /v1/pub-favorites/<cache_key> → idempotent delete by geohash-8 key
    """

    throttle_scope = "pub_favorites"
    model = PubFavorite
    tombstone_model = PubFavoriteTombstone
    request_serializer = PubFavoriteRequestSerializer
    flag = "favorite"
    list_key = "favorites"
    log_name = "pub-favorites"

    def _cap(self) -> int:
        return settings.PUB_FAVORITES_PER_ACCOUNT_CAP

    def _limit_detail(self, cap: int) -> str:
        return gettext(
            "Srdcovek můžeš mít nejvýš %(limit)s. Nějakou odeber a zkus to znovu."
        ) % {"limit": cap}


def _visited_mark_item(mark: PubVisitedMark) -> dict:
    return {**_favorite_item(mark), "city": mark.city}


class PubVisitedMarkView(_PubMarkView):
    """
    PUT /v1/pub-visited-marks → tick a pub off as visited (or take the tick back)
    GET /v1/pub-visited-marks → list all ticks of the account
    """

    throttle_scope = "pub_visited_marks"
    model = PubVisitedMark
    tombstone_model = PubVisitedMarkTombstone
    request_serializer = PubVisitedMarkRequestSerializer
    flag = "visited"
    list_key = "visited"
    log_name = "pub-visited-marks"

    def _cap(self) -> int:
        return settings.PUB_VISITED_MARKS_PER_ACCOUNT_CAP

    def _limit_detail(self, cap: int) -> str:
        return gettext(
            "Odškrtnutých hospod můžeš mít nejvýš %(limit)s. Nějakou odeber a zkus to znovu."
        ) % {"limit": cap}

    def _item(self, mark) -> dict:
        return _visited_mark_item(mark)

    def _fields(self, data: dict) -> dict:
        return {**super()._fields(data), "city": data.get("city") or ""}


def _visit_item(visit: PubVisit) -> dict:
    """Serialize one PubVisit to the wire shape the mobile app expects."""
    return {
        "client_id": str(visit.client_id),
        "cache_key": visit.cache_key,
        "name": visit.name,
        "lat": visit.lat,
        "lng": visit.lng,
        "city": visit.city,
        "external_id": visit.external_id,
        "started_at": visit.started_at.isoformat(),
        "ended_at": visit.ended_at.isoformat() if visit.ended_at else None,
        "closed_at": visit.closed_at.isoformat() if visit.closed_at else None,
        "updated_at": visit.client_updated_at.isoformat(),
        "party_code": visit.party_evening.join_code if visit.party_evening_id else None,
    }


def _visit_items(visits) -> list[dict]:
    """Visits as the app reads them, with repaired pub identities projected.

    Released maps recreate missing catalogue markers from these fields. Reads
    show the repaired pub while history, export data and client conflict
    timestamps keep the original.
    """
    items = [_visit_item(visit) for visit in visits]
    identities = resolve_pub_identities(items)
    for item, identity in zip(items, identities, strict=True):
        if identity.canonical_id is not None:
            item.update(
                cache_key=identity.cache_key,
                name=identity.name,
                lat=identity.lat,
                lng=identity.lng,
                city=identity.city,
                external_id=identity.external_id,
            )
    return items


def _export_visit_item(visit: PubVisit) -> dict:
    """Account-export variant of :func:`_visit_item`: no join code, only the
    linked evening's stable public id."""
    item = _visit_item(visit)
    del item["party_code"]
    item["party_evening_id"] = (
        str(visit.party_evening.public_id) if visit.party_evening_id else None
    )
    return item


class PubVisitView(APIView):
    """
    POST   /v1/pub-visits              → push one explicit visit (upsert)
    GET    /v1/pub-visits              → list all visits of the account
    DELETE /v1/pub-visits/<client_id>  → idempotent delete by client_id

    Records that the user spent an evening at a pub even when no beer was
    counted. Idempotent on (account, client_id): a re-POST (offline retry, or a
    later POST filling in ``ended_at`` / ``closed_at``) updates the same row.
    ``cache_key`` is the geohash-8 cell computed server-side. Throttled per-IP (scope
    "pub_visits").
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pub_visits"

    def get(self, request: Request) -> Response:
        """``?since=`` works as on GET /v1/drinks. A visit also counts as
        changed when the pub it resolves to was merged or edited since."""
        visits = PubVisit.objects.filter(account=request.user).select_related("party_evening")
        changes, since = _diary_changes_since(request)
        try:
            if changes:
                started = dj_timezone.now()
                changed = visits
                if since is not None:
                    repaired_pubs = PubAlias.objects.filter(
                        cache_key__in=visits.values("cache_key"),
                    ).filter(Q(updated_at__gt=since) | Q(canonical_pub__updated_at__gt=since))
                    changed = visits.filter(
                        Q(updated_at__gt=since) | Q(cache_key__in=repaired_pubs.values("cache_key"))
                    )
                live_ids = list(visits.order_by().values_list("client_id", flat=True))
                body = _diary_changes_envelope(
                    "visits",
                    _visit_items(changed),
                    started=started,
                    full=since is None,
                    live_ids=live_ids,
                    removed=(
                        []
                        if since is None
                        else _diary_removed_since(
                            request.user, OfflineMutationTombstone.Resource.PUB_VISIT, since, live_ids
                        )
                    ),
                )
                return Response(body, status=status.HTTP_200_OK)
            rows, page = _optional_snapshot_page(request, visits)
            items = _visit_items(rows)
        except ValueError:
            return Response({"detail": "Invalid pagination."}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001
            logger.error("pub-visits: unexpected error listing visits: %s", exc, exc_info=True)
            return _internal_error()
        return Response({"visits": items, **page}, status=status.HTTP_200_OK)

    def post(self, request: Request) -> Response:
        serializer = PubVisitRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        data["updated_at"] = bounded_client_time(data["updated_at"])
        identity = _resolve_pub_input(data)
        cache_key = identity.cache_key

        try:
            with transaction.atomic():
                account = (
                    Account.objects.select_for_update()
                    .filter(pk=request.user.pk, status=Account.Status.ACTIVE)
                    .first()
                )
                if account is None:
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                tombstone = OfflineMutationTombstone.objects.filter(
                    account=account,
                    resource=OfflineMutationTombstone.Resource.PUB_VISIT,
                    client_id=data["client_id"],
                ).first()
                if (
                    tombstone is not None
                    and tombstone.client_updated_at is not None
                    and data["updated_at"] <= tombstone.client_updated_at
                ):
                    return Response(
                        {
                            "accepted": True,
                            "duplicate": True,
                            "cache_key": cache_key,
                            "applied": False,
                            "removed": True,
                        },
                        status=status.HTTP_200_OK,
                    )
                existing = (
                    PubVisit.objects.select_for_update()
                    .filter(account=account, client_id=data["client_id"])
                    .first()
                )
                if existing is not None and existing.client_updated_at > data["updated_at"]:
                    return Response(
                        {
                            "accepted": True,
                            "duplicate": True,
                            "cache_key": existing.cache_key,
                            "applied": False,
                        },
                        status=status.HTTP_200_OK,
                    )

                party_evening = _locked_party_evening_for_entry(
                    account,
                    data.get("party_code"),
                    occurred_at=data["started_at"],
                    occurred_until=data.get("ended_at"),
                )
                # A visit is commonly closed after the table ended. Preserve
                # the association established by its first POST rather than
                # clearing it when the same now-stale code arrives on update.
                party_evening_id = (
                    party_evening.pk
                    if party_evening is not None
                    else (existing.party_evening_id if existing is not None else None)
                )

                visit, created = PubVisit.objects.update_or_create(
                    account=account,
                    client_id=data["client_id"],
                    defaults={
                        "cache_key": cache_key,
                        "name": data["name"],
                        "lat": data["lat"],
                        "lng": data["lng"],
                        "city": data.get("city") or "",
                        "external_id": data.get("external_id") or "",
                        "started_at": data["started_at"],
                        "ended_at": data.get("ended_at"),
                        # Omitted by released clients; explicit null resumes
                        # a timeout-archived session in current clients.
                        "closed_at": data.get(
                            "closed_at", existing.closed_at if existing is not None else None
                        ),
                        "client_updated_at": data["updated_at"],
                        "party_evening_id": party_evening_id,
                    },
                )
                if existing is not None and (
                    existing.cache_key != cache_key
                    or not _same_table_pub(existing, visit)
                    or (existing.closed_at is not None and visit.closed_at is None)
                ):
                    # Moving a visit to another pub (even next door, in the
                    # same map cell) or resuming a closed one
                    # starts its server-side clock again: "Kdo tu sedí s tebou"
                    # trusts created_at as the time the server has seen the
                    # account sitting at this pub since.
                    PubVisit.objects.filter(pk=visit.pk).update(created_at=dj_timezone.now())
                elif created and visit.closed_at is not None:
                    # A past visit delivered late (offline queue, history seed)
                    # must not become the account's newest one and hide the
                    # table; it counts from when it began. Resuming it resets.
                    PubVisit.objects.filter(pk=visit.pk).update(
                        created_at=min(visit.started_at, dj_timezone.now())
                    )
                closed_at = data.get("closed_at")
                if closed_at is not None:
                    # A delayed departure must not end a later return to the
                    # same pub, another pub's broadcast, or a future plan.
                    FriendPubActivity.objects.filter(
                        account=account,
                        cache_key=cache_key,
                        active=True,
                    ).filter(
                        Q(kind=FriendPubActivity.Kind.LIVE, started_at__lte=closed_at)
                        | Q(kind=FriendPubActivity.Kind.PLAN, scheduled_for__lte=closed_at)
                    ).update(active=False, updated_at=dj_timezone.now())
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-visits: unexpected error saving visit (%s)",
                type(exc).__name__,
            )
            return _internal_error()

        return Response(
            {
                "accepted": True,
                "duplicate": not created,
                "cache_key": cache_key,
                "applied": True,
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request: Request, client_id) -> Response:
        serializer = PubVisitDeleteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        revision = serializer.validated_data.get("updated_at")
        try:
            with transaction.atomic():
                account = Account.objects.select_for_update().filter(
                    pk=request.user.pk, status=Account.Status.ACTIVE
                ).first()
                if account is None:
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                visits = PubVisit.objects.filter(account=account, client_id=client_id)
                existing = visits.first()
                # The counter keeps a visit UUID after removing its last drink.
                # A deletion wins against older writes, not future additions.
                if revision is None and existing is not None:
                    revision = existing.client_updated_at
                if revision is not None:
                    marker, _ = OfflineMutationTombstone.objects.get_or_create(
                        account=account,
                        resource=OfflineMutationTombstone.Resource.PUB_VISIT,
                        client_id=client_id,
                    )
                    if marker.client_updated_at is None or revision > marker.client_updated_at:
                        marker.client_updated_at = revision
                        marker.deleted_at = dj_timezone.now()
                        marker.save(update_fields=["client_updated_at", "deleted_at"])
                    visits = visits.filter(client_updated_at__lte=marker.client_updated_at)
                newest_id = (
                    PubVisit.objects.filter(account=account)
                    .order_by("-created_at", "-id")
                    .values_list("id", flat=True)
                    .first()
                )
                # Legacy DELETE of a missing UUID carries no revision. Retain its
                # successful no-op instead of permanently banning that visit.
                deleted_count, _ = visits.delete()
                if deleted_count and not PubVisit.objects.filter(pk=newest_id).exists():
                    # Removing the newest visit must not hand the table to an
                    # older one elsewhere with its old server clock. Only the
                    # visit that becomes the newest restarts, so the rest keep
                    # their order.
                    fallback_id = (
                        PubVisit.objects.filter(account=account)
                        .order_by("-created_at", "-id")
                        .values_list("id", flat=True)
                        .first()
                    )
                    PubVisit.objects.filter(pk=fallback_id, closed_at__isnull=True).update(
                        created_at=dj_timezone.now()
                    )
        except Exception as exc:  # noqa: BLE001
            logger.error("pub-visits: unexpected error deleting visit (%s)", type(exc).__name__)
            return _internal_error()
        return Response({"deleted": deleted_count > 0}, status=status.HTTP_200_OK)


# Bounds the query a client can make the stats read exclude per request.
_MY_STATS_MAX_EXCLUDED_DRINKS = 100


def _excluded_drink_client_ids(request: Request) -> set[uuid.UUID]:
    client_ids = set()
    raw_ids = request.query_params.get("exclude_client_ids", "")
    for raw_id in raw_ids.split(",")[:_MY_STATS_MAX_EXCLUDED_DRINKS]:
        try:
            client_ids.add(uuid.UUID(raw_id.strip()))
        except ValueError:
            continue
    return client_ids


class MyStatsView(APIView):
    """
    GET /v1/me/stats

    Personal beer stats for the signed-in account: lifetime totals, per-pub
    tallies, personal records, and additive monthly/yearly period summaries.
    Read-only and the durable, server-side mirror of the app's local "Výkon"
    model — an account holder keeps stats beyond the device's 50-evening cap, and
    the same numbers later feed the Pivní Wrapped. An account that has logged
    nothing gets a 200 with zeroes / nulls (never a 404). Auth required (401
    without a valid token); repeated aggregate rebuilds have their own read
    throttle budget.
    New clients may pass an IANA ``timezone`` query parameter; invalid or absent
    values use Europe/Prague for backwards compatibility. They may also pass
    ``exclude_client_ids`` (comma-separated drink UUIDs) for drinks removed on
    the device whose DELETE has not landed yet; malformed IDs are ignored. The
    additive ``excluded_drink_count`` tells such clients the server applied it.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "stats"

    def get(self, request: Request) -> Response:
        exclude_drinking_day = None
        raw_exclude_day = request.query_params.get("exclude_drinking_day")
        if raw_exclude_day:
            try:
                exclude_drinking_day = date.fromisoformat(raw_exclude_day)
            except ValueError:
                # Additive hint for 3.0 recap clients. Older or malformed
                # callers still receive the released lifetime payload.
                exclude_drinking_day = None
        exclude_client_ids = _excluded_drink_client_ids(request)
        try:
            payload = compute_my_stats(
                request.user,
                timezone_name=request.query_params.get("timezone"),
                exclude_drinking_day=exclude_drinking_day,
                exclude_client_ids=exclude_client_ids,
                # Additive: the full pub list screen asks for every pub, released apps get the top 8.
                **({"top_pubs_limit": ALL_TOP_PUBS_LIMIT} if request.query_params.get("top_pubs") == "all" else {}),
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("me-stats: unexpected error computing stats: %s", exc, exc_info=True)
            return _internal_error()
        payload["excluded_drink_count"] = len(exclude_client_ids)
        return Response(payload, status=status.HTTP_200_OK)


def _wrapped_crew_names(account: Account) -> dict[int, str]:
    blocked_ids = _blocked_account_ids(account)
    friend_ids = [fid for fid in _accepted_friend_ids(account) if fid not in blocked_ids]
    if not friend_ids:
        return {}
    friends = Account.objects.filter(
        id__in=friend_ids,
        status=Account.Status.ACTIVE,
        ghost_mode=False,
        share_drinks_with_parta=True,
    ).values_list("id", "display_name", "nickname")
    return {
        fid: (display_name or "").strip() or (nickname or "").strip() or gettext("Kamarád")
        for fid, display_name, nickname in friends
    }


class MyWrappedView(APIView):
    """
    GET /v1/me/wrapped/<year>

    The yearly beer recap (Pivní rok) for the signed-in account, anonymous
    included. Only ``WRAPPED_YEAR`` exists; any other year is a 404. An account
    without a counted beer gets a 200 with zeroes and null cards. Accepts the
    same ``exclude_client_ids`` as ``/v1/me/stats`` so drinks the device already
    removed do not count. The crew card only considers accepted, active,
    unblocked friends who are not in ghost mode and share drinks with the party.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "wrapped"

    def get(self, request: Request, year: int) -> Response:
        if year != WRAPPED_YEAR:
            return Response(
                {"detail": "Wrapped not found.", "code": "wrapped_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        try:
            payload = compute_wrapped(
                request.user,
                year=year,
                exclude_client_ids=_excluded_drink_client_ids(request),
                friend_names=_wrapped_crew_names(request.user),
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("me-wrapped: unexpected error computing wrapped (%s)", type(exc).__name__, exc_info=True)
            return _internal_error()
        return Response(payload, status=status.HTTP_200_OK)


def _account_from_request(request: Request) -> Account | None:
    user = getattr(request, "user", None)
    return user if isinstance(user, Account) else None


def _update_usage_stats(events: list[ClientEvent]) -> None:
    """Fold one account's client events, oldest first, into its usage counters."""

    if not events or events[0].account_id is None:
        return

    added: Counter[str] = Counter()
    latest: dict[str, object] = {}
    for event in events:
        latest["last_event_at"] = event.created_at
        if event.app_version:
            latest["last_app_version"] = event.app_version
        if event.platform:
            latest["last_platform"] = event.platform
        if event.os_version:
            latest["last_os_version"] = event.os_version

        if event.event == ClientEvent.Event.APP_OPEN:
            added["app_open_count"] += 1
            latest["last_app_open_at"] = event.created_at
        elif event.event == ClientEvent.Event.APP_FOREGROUND:
            added["app_foreground_count"] += 1
        elif event.event == ClientEvent.Event.WALKING_DISTANCE:
            added["walked_distance_m"] += max(0, int(event.context.get("distance_m") or 0))
        elif event.event == ClientEvent.Event.API_FAILURE:
            added["api_failure_count"] += 1

        if event.severity == ClientEvent.Severity.WARNING:
            added["client_warning_count"] += 1
        elif event.severity == ClientEvent.Severity.ERROR:
            added["client_error_count"] += 1

    stats, _ = AccountUsageStats.objects.get_or_create(account=events[0].account)
    AccountUsageStats.objects.filter(pk=stats.pk).update(
        **latest, **{field: F(field) + count for field, count in added.items()}
    )


CLIENT_EVENT_BATCH_MAX = 25


class ClientEventsView(APIView):
    """
    POST /v1/client-events

    Accept one sanitized app observability event, or up to
    CLIENT_EVENT_BATCH_MAX of them as {"events": [...]}; invalid batch items are
    dropped like an invalid single event. Auth is optional: events with a
    valid account token are linked to the anonymous account and folded into
    AccountUsageStats; unauthenticated events are still useful for aggregate
    diagnostics but cannot affect per-account leaderboards.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "client_events"

    def throttle_cost(self, request: Request) -> int:
        try:
            batch = request.data.get("events") if isinstance(request.data, dict) else None
        except APIException:
            return 1
        if isinstance(batch, list) and 1 <= len(batch) <= CLIENT_EVENT_BATCH_MAX:
            return len(batch)
        return 1

    def post(self, request: Request) -> Response:
        batch = request.data.get("events") if isinstance(request.data, dict) else None
        if batch is not None:
            if not isinstance(batch, list) or not 1 <= len(batch) <= CLIENT_EVENT_BATCH_MAX:
                return Response(
                    {"events": [f"Send 1 to {CLIENT_EVENT_BATCH_MAX} events."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            items = [ClientEventRequestSerializer(data=item) for item in batch]
            events = [item.validated_data for item in items if item.is_valid()]
        else:
            serializer = ClientEventRequestSerializer(data=request.data)
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            events = [serializer.validated_data]

        account = _account_from_request(request)

        def write() -> None:
            locked_account = None
            if account is not None:
                # Authentication can precede deletion/merge. The same
                # Account lock is used by those mutations; never recreate
                # diagnostic data for an account they already removed.
                # Account -> AccountUsageStats is the order every stats writer
                # shares (votes, drinks), so this lock comes first.
                locked_account = Account.objects.select_for_update().filter(
                    pk=account.pk, status=Account.Status.ACTIVE,
                ).first()
                if locked_account is None:
                    return
            saved = ClientEvent.objects.bulk_create(
                ClientEvent(
                    account=locked_account,
                    event=data["event"],
                    severity=data["severity"],
                    message=data.get("message") or "",
                    context=data.get("context") or {},
                    app_version=data.get("app_version") or "",
                    platform=data.get("platform") or "",
                    os_version=data.get("os_version") or "",
                )
                for data in events
            )
            _update_usage_stats(saved)

        try:
            _atomic_with_deadlock_retry(write)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "client-events: unexpected error saving event (%s)",
                type(exc).__name__,
            )
            return _internal_error()

        # No per-event INFO log: the event row is already stored with a 90-day
        # retention, while container logs have no matching rotation and would
        # keep account-linked event records beyond the documented retention.
        return Response({"accepted": True}, status=status.HTTP_202_ACCEPTED)


class PushDeviceView(APIView):
    """
    PUT/DELETE /v1/push-device

    Register or disable this install's Expo push token. The endpoint stores no
    coordinates, pub identity or notification history; reminder decisions stay
    local on the mobile device.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "push_devices"

    @staticmethod
    def _locked_device(request: Request, push_token: str) -> PushDevice:
        # get_or_create handles the unique-token insert race. Lock the winner,
        # including a disabled tombstone created before the first PUT arrived.
        device, _created = PushDevice.objects.get_or_create(
            push_token=push_token,
            defaults={"account": request.user, "enabled": False},
        )
        return PushDevice.objects.select_for_update().get(pk=device.pk)

    def put(self, request: Request) -> Response:
        serializer = PushDeviceRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        locale = data.get("locale") or ""
        revision = data.get("client_revision")
        try:
            with transaction.atomic():
                # Account deletion uses Account -> AuthToken -> PushDevice too.
                account = Account.objects.select_for_update().filter(
                    pk=request.user.pk, status=Account.Status.ACTIVE
                ).first()
                if account is None:
                    return Response({"detail": "Invalid account token."}, status=401)
                # Authentication may predate a slow request or logout. Hold the
                # same token row that revocation deletes until this write ends.
                auth_token = AuthToken.objects.select_for_update().filter(
                    token_hash=hash_account_token(request.auth), account=request.user
                ).first()
                if auth_token is None or auth_token.is_expired:
                    return Response({"detail": "Invalid account token."}, status=401)
                defaults = {
                    "account": request.user,
                    "platform": data["platform"],
                    "permission_status": data["permission_status"],
                    "enabled": data["enabled"],
                    "app_version": data.get("app_version") or "",
                    "locale": locale,
                }
                if "friend_push" in data:
                    defaults["friend_push_enabled"] = data["friend_push"]
                if revision is None:
                    # Released clients keep their original wire contract.
                    device, _created = PushDevice.objects.update_or_create(
                        push_token=data["push_token"], defaults=defaults
                    )
                else:
                    device = self._locked_device(request, data["push_token"])
                    if revision <= (device.client_revision or 0):
                        return Response({"applied": False}, status=status.HTTP_200_OK)
                    for key, value in defaults.items():
                        setattr(device, key, value)
                    device.client_revision = revision
                    device.save()
                remember_account_locale(request.user, locale)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "push-device: unexpected error registering token",
                extra={"observability": {"error": exc.__class__.__name__}},
            )
            return _internal_error()

        return Response(PushDeviceResponseSerializer(device).data, status=status.HTTP_200_OK)

    def delete(self, request: Request) -> Response:
        serializer = PushDeviceDeleteSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        revision = data.get("client_revision")
        try:
            if revision is None:
                disabled = PushDevice.objects.filter(
                    account=request.user, enabled=True, push_token=data["push_token"]
                ).update(
                    enabled=False,
                    permission_status=PushDevice.PermissionStatus.DENIED,
                    updated_at=dj_timezone.now(),
                )
            else:
                with transaction.atomic():
                    account = Account.objects.select_for_update().filter(
                        pk=request.user.pk, status=Account.Status.ACTIVE
                    ).first()
                    if account is None:
                        return Response({"disabled": 0}, status=status.HTTP_200_OK)
                    device = self._locked_device(request, data["push_token"])
                    # A previous account cannot disable a token reassigned after
                    # sign-in, even if its delayed logout has a higher revision.
                    if device.account_id != request.user.pk or revision <= (device.client_revision or 0):
                        return Response({"disabled": 0}, status=status.HTTP_200_OK)
                    disabled = int(device.enabled)
                    device.enabled = False
                    device.permission_status = PushDevice.PermissionStatus.DENIED
                    device.client_revision = revision
                    device.save()
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "push-device: unexpected error disabling token",
                extra={"observability": {"error": exc.__class__.__name__}},
            )
            return _internal_error()

        return Response({"disabled": disabled}, status=status.HTTP_200_OK)


def _live_friends_payload(request, friend_ids, now, activity_context) -> list[dict]:
    """Friends' live pub activities the viewer may see. ``friend_ids`` come stripped of blocked accounts."""

    active = (
        _apply_friend_activity_visibility(
            FriendPubActivity.objects.filter(
                account_id__in=friend_ids,
                active=True,
                expires_at__gt=now,
                kind=FriendPubActivity.Kind.LIVE,
                account__status=Account.Status.ACTIVE,
            ),
            request.user,
        )
        # A friend who toggles ghost mode vanishes from everyone else's feed
        # immediately (their own broadcast row is kept for their own view).
        .exclude(account__ghost_mode=True)
        .select_related("account")
        .prefetch_related(*_friend_activity_prefetches())
        .order_by("-started_at")[:20]
    )
    return FriendPubActivitySerializer(active, many=True, context=activity_context).data


def _my_live_activity_payload(request, now, activity_context) -> dict | None:
    activity = (
        FriendPubActivity.objects.filter(
            account=request.user,
            active=True,
            expires_at__gt=now,
            kind=FriendPubActivity.Kind.LIVE,
        )
        .select_related("account")
        .prefetch_related(*_friend_activity_prefetches())
        .order_by("-started_at")
        .first()
    )
    return FriendPubActivitySerializer(activity, context=activity_context).data if activity is not None else None


def _friend_activity_slices(
    request, friend_ids, now, activity_context, *, include_plans: bool = True
) -> dict:
    """Serialized live + plan activity slices shared by the dashboard and the poll.

    Returns ``active_friends`` / ``my_active_activity`` (kind=live) and, unless
    ``include_plans`` is off, ``plans`` / ``my_plan`` (kind=plan scheduled for the
    current Prague day). Callers pass ``friend_ids`` already stripped of blocked
    accounts. Live rows keep the exact meaning old clients expect (narrowed to
    kind=live is byte-identical for anyone without plans); plans live only in the
    new keys old clients ignore.
    """
    slices = {
        "active_friends": _live_friends_payload(request, friend_ids, now, activity_context),
        "my_active_activity": _my_live_activity_payload(request, now, activity_context),
    }
    if not include_plans:
        return slices
    prefetches = _friend_activity_prefetches()
    day_start, day_end = _prague_today_bounds(now)
    plans = (
        _apply_friend_activity_visibility(
            FriendPubActivity.objects.filter(
                account_id__in=friend_ids,
                active=True,
                kind=FriendPubActivity.Kind.PLAN,
                scheduled_for__gte=day_start,
                scheduled_for__lt=day_end,
                account__status=Account.Status.ACTIVE,
            ),
            request.user,
        )
        .exclude(account__ghost_mode=True)
        .select_related("account")
        .prefetch_related(*prefetches)
        .order_by("scheduled_for")[:20]
    )
    my_plan = (
        FriendPubActivity.objects.filter(
            account=request.user,
            active=True,
            kind=FriendPubActivity.Kind.PLAN,
            scheduled_for__gte=day_start,
            scheduled_for__lt=day_end,
        )
        .select_related("account")
        .prefetch_related(*prefetches)
        .order_by("scheduled_for")
        .first()
    )
    return {
        **slices,
        "plans": FriendPubActivitySerializer(plans, many=True, context=activity_context).data,
        "my_plan": (
            FriendPubActivitySerializer(my_plan, context=activity_context).data
            if my_plan is not None
            else None
        ),
    }


def _friend_presence_slice(
    request: Request,
    friend_ids: list[int],
    now: datetime,
) -> dict:
    """Return friends' inferred pub presence and the caller's own presence.

    The read stays bounded to the configured recent window. Visits, profiles,
    and a visible live activity id are loaded in one query; drink counts and the
    latest non-suspect drink name are resolved for every selected visit in one
    grouped query.
    """

    account_ids = [request.user.id, *friend_ids]
    cutoff = now - timedelta(minutes=settings.FRIEND_PRESENCE_WINDOW_MINUTES)

    activity_target_rows = FriendPubActivityRecipient.objects.filter(activity_id=OuterRef("pk"))
    active_activity = (
        FriendPubActivity.objects.filter(
            account_id=OuterRef("account_id"),
            active=True,
            kind=FriendPubActivity.Kind.LIVE,
            expires_at__gt=now,
        )
        .annotate(
            has_explicit_targets=Exists(activity_target_rows),
            targets_viewer=Exists(activity_target_rows.filter(account=request.user)),
        )
        .filter(Q(account=request.user) | Q(has_explicit_targets=False) | Q(targets_viewer=True))
        .order_by("-started_at", "-id")
    )

    visits = (
        PubVisit.objects.filter(account_id__in=account_ids, closed_at__isnull=True).filter(
            Q(ended_at__gte=cutoff) | Q(started_at__gte=cutoff)
        )
        .annotate(
            last_seen_at=Coalesce("ended_at", "started_at"),
            presence_activity_id=Subquery(active_activity.values("public_id")[:1]),
        )
        .filter(last_seen_at__gte=cutoff)
        .filter(
            Q(account=request.user)
            | Q(
                account__status=Account.Status.ACTIVE,
                account__ghost_mode=False,
                account__share_drinks_with_parta=True,
            )
        )
        .select_related("account")
        .order_by("-last_seen_at", "-started_at", "-id")
    )

    selected_visits: list[PubVisit] = []
    seen_accounts: set[int] = set()
    for visit in visits:
        if visit.account_id in seen_accounts:
            continue
        seen_accounts.add(visit.account_id)
        selected_visits.append(visit)

    drink_stats: dict[tuple[int, str], dict] = {}
    if selected_visits:
        started_at_case = Case(
            *[
                When(
                    account_id=visit.account_id,
                    cache_key=visit.cache_key,
                    then=Value(visit.started_at),
                )
                for visit in selected_visits
            ],
            default=Value(None),
            output_field=DateTimeField(),
        )
        canonical_name = Coalesce(
            NullIf("beer_product_name", Value("")),
            NullIf("beer_brand_name", Value("")),
            "beer_name",
            output_field=TextField(),
        )
        latest_drink_name = (
            DrinkLog.objects.filter(
                account_id=OuterRef("account_id"),
                cache_key=OuterRef("cache_key"),
                drank_at__gte=OuterRef("presence_started_at"),
                is_suspect=False,
            )
            .annotate(canonical_name=canonical_name)
            .order_by("-drank_at", "-id")
            .values("canonical_name")[:1]
        )
        account_id_set = {visit.account_id for visit in selected_visits}
        cache_keys = {visit.cache_key for visit in selected_visits}
        earliest_start = min(visit.started_at for visit in selected_visits)
        stat_rows = (
            DrinkLog.objects.filter(
                account_id__in=account_id_set,
                cache_key__in=cache_keys,
                drank_at__gte=earliest_start,
                is_suspect=False,
            )
            .annotate(presence_started_at=started_at_case)
            .filter(
                presence_started_at__isnull=False,
                drank_at__gte=F("presence_started_at"),
            )
            .values("account_id", "cache_key", "presence_started_at")
            .annotate(
                beers=Count(
                    "id",
                    filter=Q(drink_type=DrinkLog.DrinkType.BEER),
                ),
                last_drink_name=Subquery(latest_drink_name),
            )
        )
        drink_stats = {(row["account_id"], row["cache_key"]): row for row in stat_rows}

    profile_context = _friend_profile_context(request)
    visit_ids = [visit.id for visit in selected_visits]
    cheer_counts = dict(
        PubVisitReaction.objects.filter(visit_id__in=visit_ids)
        .values("visit_id")
        .annotate(n=Count("id"))
        .values_list("visit_id", "n")
    )
    my_cheers = set(
        PubVisitReaction.objects.filter(visit_id__in=visit_ids, account=request.user).values_list(
            "visit_id", flat=True
        )
    )

    def _payload(visit: PubVisit) -> dict:
        stats_row = drink_stats.get((visit.account_id, visit.cache_key), {})
        return {
            "account": FriendProfileSerializer(
                visit.account,
                context=profile_context,
            ).data,
            "pub_name": visit.name,
            "pub_city": visit.city,
            "cache_key": visit.cache_key,
            "lat": visit.lat,
            "lng": visit.lng,
            "since": visit.started_at,
            "last_seen_at": visit.last_seen_at,
            "beers": int(stats_row.get("beers") or 0),
            "last_drink_name": stats_row.get("last_drink_name") or None,
            "activity_id": (
                str(visit.presence_activity_id) if visit.presence_activity_id is not None else None
            ),
            # Additive: "Na zdraví" to this sitting, see FriendCheerView.
            "reactions": {"cheers": cheer_counts.get(visit.id, 0)},
            "my_reaction": "cheers" if visit.id in my_cheers else None,
        }

    presence: list[dict] = []
    my_presence = None
    for visit in selected_visits:
        item = _payload(visit)
        if visit.account_id == request.user.id:
            item["visible_to_parta"] = bool(
                request.user.status == Account.Status.ACTIVE
                and not request.user.ghost_mode
                and request.user.share_drinks_with_parta
            )
            my_presence = item
        else:
            presence.append(item)
    return {"presence": presence, "my_presence": my_presence}


class FriendsView(APIView):
    """
    GET /v1/friends

    Social dashboard payload: accepted friends, incoming/outgoing requests,
    active friend pub statuses (kind=live), today's plans (kind=plan) and recent
    in-app notifications. Blocked accounts (either direction) are excluded from
    every list. Reads use the separate ``friends_dashboard`` throttle budget so
    the bounded live poll never starves the friend write budget.

    ``?view=compact`` is the dashboard the current app reads: no following,
    followers, leaderboard, streak, block list, unread count or day plans, and only
    the unread notifications. None of those are computed for it. The website reads it too.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        now = dj_timezone.now()
        compact = request.query_params.get("view") == "compact"
        context = _friend_profile_context(request)
        blocked_ids = _blocked_account_ids(request.user)
        activity_context = _friend_activity_context(request, blocked_ids)

        pagination_requested = any(
            name in request.query_params for name in ("limit", "cursor", "following_cursor")
        )
        try:
            page_limit = int(request.query_params.get("limit", "100"))
            friendship_cursor = int(request.query_params.get("cursor", "0"))
            following_cursor = int(request.query_params.get("following_cursor", "0"))
        except TypeError, ValueError:
            return Response(
                {"detail": "Invalid pagination."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not 1 <= page_limit <= 100 or friendship_cursor < 0 or following_cursor < 0:
            return Response(
                {"detail": "Invalid pagination."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        friendships_queryset = (
            Friendship.objects.filter(Q(requester=request.user) | Q(recipient=request.user))
            .select_related("requester", "recipient")
            .order_by("-updated_at")
        )
        if pagination_requested:
            friendships_queryset = friendships_queryset.filter(id__gt=friendship_cursor).order_by(
                "id"
            )
            friendship_rows = list(friendships_queryset[: page_limit + 1])
            friendships_have_more = len(friendship_rows) > page_limit
            friendships = friendship_rows[:page_limit]
        else:
            friendships = list(friendships_queryset)
            friendships_have_more = False

        def _other(row):
            return row.recipient if row.requester_id == request.user.id else row.requester

        accepted = [
            row
            for row in friendships
            if row.status == Friendship.Status.ACCEPTED
            and _is_active_account(_other(row))
            and _other(row).id not in blocked_ids
        ]
        incoming = [
            row
            for row in friendships
            if row.status == Friendship.Status.PENDING
            and row.recipient_id == request.user.id
            and _is_active_account(row.requester)
            and row.requester_id not in blocked_ids
        ]
        outgoing = [
            row
            for row in friendships
            if row.status == Friendship.Status.PENDING
            and row.requester_id == request.user.id
            and _is_active_account(row.recipient)
            and row.recipient_id not in blocked_ids
        ]

        friend_accounts = [_other(row) for row in accepted]
        page_friend_ids = [account.id for account in friend_accounts]
        if pagination_requested:
            all_friend_ids = [
                friend_id
                for friend_id in _accepted_friend_ids(request.user)
                if friend_id not in blocked_ids
            ]
        else:
            all_friend_ids = page_friend_ids
        if compact:
            following, following_rows, following_count, following_have_more = [], [], None, False
        else:
            following, following_rows, following_count, following_have_more = self._following(
                request, blocked_ids, context, pagination_requested, page_limit, following_cursor
            )
        shared_stats, shared_dates = _shared_pub_stats(request.user, page_friend_ids)
        slices = _friend_activity_slices(
            request, all_friend_ids, now, activity_context, include_plans=not compact
        )
        presence_slice = _friend_presence_slice(request, all_friend_ids, now)
        from .parta_views import home_presence_slice

        home_presence = home_presence_slice(request.user, all_friend_ids, now)

        notification_base = (
            FriendNotification.objects.filter(recipient=request.user)
            .filter(
                Q(actor__isnull=True)
                | Q(actor__status=Account.Status.ACTIVE, actor__ghost_mode=False)
            )
            .filter(
                Q(activity__isnull=True)
                | Q(activity__account=request.user)
                | Q(
                    activity__account__status=Account.Status.ACTIVE,
                    activity__account__ghost_mode=False,
                )
            )
            .exclude(actor_id__in=blocked_ids)
        )
        if compact:
            notification_base = notification_base.filter(read_at__isnull=True)
        notifications = notification_base.select_related(
            "actor", "friendship", "activity", "activity__account"
        ).order_by("-created_at")[:30]

        response_body = {
            "friends": FriendProfileSerializer(friend_accounts, many=True, context=context).data,
            "friend_stats": {
                str(account.public_id): _friend_stats_item(shared_stats.get(account.id, {}))
                for account in friend_accounts
            },
            "incoming_requests": FriendshipSerializer(incoming, many=True, context=context).data,
            "outgoing_requests": FriendshipSerializer(outgoing, many=True, context=context).data,
            **slices,
            "presence": presence_slice["presence"],
            "my_presence": presence_slice["my_presence"],
            "home_presence": home_presence,
            "notifications": FriendNotificationSerializer(
                notifications, many=True, context=context
            ).data,
            "settings": _friend_settings_payload(request.user),
        }
        if not compact:
            response_body.update(
                {
                    "following": following,
                    "followers_count": (
                        Follow.objects.filter(
                            target=request.user,
                            follower__status=Account.Status.ACTIVE,
                        ).count()
                        if request.user.is_public
                        else 0
                    ),
                    "unread_count": notification_base.filter(read_at__isnull=True).count(),
                    "streak": _party_streak(shared_dates),
                    "leaderboard": self._build_leaderboard(
                        request, friend_accounts, shared_stats, now, context
                    ),
                    "blocked_ids": [
                        str(public_id)
                        for public_id in FriendBlock.objects.filter(
                            blocker=request.user
                        ).values_list("blocked__public_id", flat=True)
                    ],
                }
            )
        if pagination_requested:
            response_body.update(
                {
                    "next_cursor": (
                        friendships[-1].id if friendships_have_more and friendships else None
                    ),
                    "following_next_cursor": (
                        following_rows[-1].id if following_have_more and following_rows else None
                    ),
                    "truncated": friendships_have_more or following_have_more,
                    "friends_count": len(all_friend_ids),
                    "following_count": following_count,
                    "friends_truncated": friendships_have_more,
                    "following_truncated": following_have_more,
                }
            )
        return Response(response_body, status=status.HTTP_200_OK)

    @staticmethod
    def _following(request, blocked_ids, context, pagination_requested, page_limit, following_cursor):
        """Public accounts I follow, each with the last beer from their public nights."""
        latest_followed_beer = (
            DrinkLog.objects.filter(
                account_id=OuterRef("target_id"),
                drink_type=DrinkLog.DrinkType.BEER,
                is_suspect=False,
            )
            .filter(
                Exists(
                    PublishedNight.objects.filter(
                        account_id=OuterRef("account_id"),
                        visibility=PublishedNight.Visibility.PUBLIC,
                        is_removed=False,
                        started_at__lte=OuterRef("drank_at"),
                        ended_at__gte=OuterRef("drank_at"),
                    )
                )
            )
            .order_by("-drank_at", "-id")
            .values("beer_name")[:1]
        )
        following_queryset = (
            Follow.objects.filter(
                follower=request.user,
                target__status=Account.Status.ACTIVE,
                target__is_public=True,
            )
            .exclude(target_id__in=blocked_ids)
            .select_related("target")
            .annotate(last_drink=Subquery(latest_followed_beer))
            .order_by("-created_at", "-id")
        )
        following_count = following_queryset.count() if pagination_requested else None
        if pagination_requested:
            following_queryset = following_queryset.filter(id__gt=following_cursor).order_by("id")
            following_page = list(following_queryset[: page_limit + 1])
            following_have_more = len(following_page) > page_limit
            following_rows = following_page[:page_limit]
        else:
            following_rows = list(following_queryset)
            following_have_more = False
        following_profiles = FriendProfileSerializer(
            [row.target for row in following_rows],
            many=True,
            context=context,
        ).data
        following = [
            {**profile, "last_drink": row.last_drink or None}
            for row, profile in zip(following_rows, following_profiles, strict=True)
        ]
        return following, following_rows, following_count, following_have_more

    @staticmethod
    def _build_leaderboard(
        request: Request,
        friend_accounts: list,
        shared_stats: dict,
        now,
        context: dict,
    ) -> list[dict]:
        """Party leaderboard with 30-day pub visit and beer tallies.

        Excludes accounts pending deletion. Visits and beers each come from one
        grouped query; ``shared_count`` is the shared-evening tally with me (0
        for myself). Sorted desc by visits_30d, then shared_count.

        A member who turned the drink feed off, or who is in ghost mode, gets
        ``null`` tallies rather than real ones. Being an accepted friend is not
        consent to have your drinking counted at me: the same switch already
        hides your presence and your feed, and these counters are the same
        private diary read a different way. Null, not zero — a zero reads as
        "they stopped drinking" and that is a different lie.
        """
        members = [request.user] + [
            account
            for account in friend_accounts
            if account.status != Account.Status.PENDING_DELETION
        ]
        member_ids = [account.id for account in members]
        visit_rows = (
            PubVisit.objects.filter(
                account_id__in=member_ids,
                started_at__gte=now - LEADERBOARD_WINDOW,
            )
            .values("account_id")
            .annotate(c=Count("id"))
        )
        visits_by_account = {row["account_id"]: row["c"] for row in visit_rows}
        beer_rows = (
            DrinkLog.objects.filter(
                account_id__in=member_ids,
                drink_type=DrinkLog.DrinkType.BEER,
                is_suspect=False,
                drank_at__gte=now - LEADERBOARD_WINDOW,
            )
            .values("account_id")
            .annotate(c=Count("id"))
        )
        beers_by_account = {row["account_id"]: row["c"] for row in beer_rows}

        entries = []
        for account in members:
            is_me = account.id == request.user.id
            # My own numbers are always mine to see; a friend's only when they
            # share. Ghost mode overrules the switch, exactly like presence.
            shares = is_me or (account.share_drinks_with_parta and not account.ghost_mode)
            entries.append(
                {
                    "account": FriendProfileSerializer(account, context=context).data,
                    "visits_30d": (
                        int(visits_by_account.get(account.id, 0)) if shares else None
                    ),
                    "beers_30d": (
                        int(beers_by_account.get(account.id, 0)) if shares else None
                    ),
                    "shared_count": 0
                    if is_me
                    else int(shared_stats.get(account.id, {}).get("shared_count") or 0),
                    "is_me": is_me,
                }
            )
        entries.sort(key=lambda e: (e["visits_30d"] or 0, e["shared_count"]), reverse=True)
        return entries


def _friend_signal_counts(viewer: Account, blocked_ids) -> dict[str, int]:
    """Pending requests and unread notifications behind the Parta badge."""

    incoming_count = (
        Friendship.objects.filter(
            recipient=viewer,
            status=Friendship.Status.PENDING,
            requester__status=Account.Status.ACTIVE,
        )
        .exclude(requester_id__in=blocked_ids)
        .count()
    )
    unread_count = (
        FriendNotification.objects.filter(recipient=viewer, read_at__isnull=True)
        .filter(
            Q(actor__isnull=True)
            | Q(actor__status=Account.Status.ACTIVE, actor__ghost_mode=False)
        )
        .filter(
            Q(activity__isnull=True)
            | Q(activity__account=viewer)
            | Q(
                activity__account__status=Account.Status.ACTIVE,
                activity__account__ghost_mode=False,
            )
        )
        .exclude(actor_id__in=blocked_ids)
        .count()
    )
    from .parta_chat import unread_message_count

    return {
        "incoming_count": incoming_count,
        "unread_count": unread_count,
        "unread_messages": unread_message_count(viewer),
    }


class FriendsLiveView(APIView):
    """
    GET /v1/friends/live

    Cheap poll slice backing the bounded 30–45s live poll: just the live/plan
    activity slices plus lightweight counts, with none of the dashboard's
    365-day shared-stats scan or leaderboard query. Uses the ``friends_dashboard``
    throttle budget. Old backends 404 this, so the client falls back to the full
    dashboard.

    ``?view=parta`` is what an open Parta polls: the invitations from
    ``GET /v1/friends/plans`` come in the same answer as ``parta_plans``, and the
    day's ``plans`` / ``my_plan`` that only released apps read are left out. The
    body holds no clock, so an unchanged party answers a conditional GET with 304.

    ``?view=map`` answers only ``active_friends`` for the screens that draw friends
    at pubs, ``?view=badge`` adds what lights the Parta tab badge.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        now = dj_timezone.now()
        view = request.query_params.get("view")
        parta_view = view == "parta"
        blocked_ids = _blocked_account_ids(request.user)
        activity_context = _friend_activity_context(request, blocked_ids)

        friend_ids = [fid for fid in _accepted_friend_ids(request.user) if fid not in blocked_ids]
        if view in ("map", "badge"):
            light = {"active_friends": _live_friends_payload(request, friend_ids, now, activity_context)}
            if view == "badge":
                light["my_active_activity"] = _my_live_activity_payload(request, now, activity_context)
                light.update(_friend_signal_counts(request.user, blocked_ids))
            return Response(light, status=status.HTTP_200_OK)
        slices = _friend_activity_slices(
            request, friend_ids, now, activity_context, include_plans=not parta_view
        )
        presence_slice = _friend_presence_slice(request, friend_ids, now)
        from .parta_views import home_presence_slice, parta_plans

        body = {
            **slices,
            "presence": presence_slice["presence"],
            "my_presence": presence_slice["my_presence"],
            "home_presence": home_presence_slice(request.user, friend_ids, now),
            **_friend_signal_counts(request.user, blocked_ids),
        }
        if parta_view:
            body["parta_plans"] = parta_plans(request, friend_ids, now)
        return Response(body, status=status.HTTP_200_OK)


def _encode_friend_drink_feed_cursor(row: DrinkLog) -> str:
    payload = json.dumps(
        {"drank_at": row.drank_at.isoformat(), "id": row.pk},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_friend_drink_feed_cursor(value: str) -> tuple[datetime, int]:
    try:
        padded = value + "=" * (-len(value) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
        drank_at = datetime.fromisoformat(payload["drank_at"])
        row_id = payload["id"]
        if dj_timezone.is_naive(drank_at) or type(row_id) is not int or row_id < 1:
            raise ValueError
    except (
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
        UnicodeError,
        binascii.Error,
    ) as exc:
        raise ValueError("Invalid friend drink feed cursor.") from exc
    return drank_at, row_id


def _friend_drink_session_key(row: DrinkLog) -> tuple[int, date, str]:
    location_key = row.cache_key or f"ctx:{row.place_context}"
    return row.account_id, drinking_day(row.drank_at), location_key


def _canonical_drink_name(row: DrinkLog) -> str:
    return (
        (row.beer_product_name or "").strip()
        or (row.beer_brand_name or "").strip()
        or (row.beer_name or "").strip()
    )


def _friend_drink_session_payload(
    rows: list[DrinkLog],
    *,
    viewer: Account,
    profile_context: dict,
) -> dict:
    newest = rows[0]
    session_key = _friend_drink_session_key(newest)
    stable_source = f"{newest.account.public_id}|{session_key[1].isoformat()}|{session_key[2]}"
    stable_id = "drink-session:" + hashlib.sha256(stable_source.encode("utf-8")).hexdigest()[:24]

    item_counts = Counter(
        (row.drink_type, row.serving_type, _canonical_drink_name(row)) for row in rows
    )
    drink_type_counts = Counter(row.drink_type for row in rows)
    items = [
        {
            "drink_type": drink_type,
            "serving_type": serving_type,
            "name": name,
            "count": count,
        }
        for (drink_type, serving_type, name), count in sorted(
            item_counts.items(),
            key=lambda item: (
                -item[1],
                item[0][2].casefold(),
                item[0][0],
                item[0][1],
            ),
        )[:6]
    ]

    place_context = newest.place_context
    pub_name = None
    pub_city = None
    cache_key = None
    lat = None
    lng = None
    if place_context == DrinkLog.PlaceContext.PUB:
        non_empty_names = Counter(row.name.strip() for row in rows if row.name.strip())
        common_name = non_empty_names.most_common(1)[0][0] if non_empty_names else None
        location_row = next(
            (row for row in rows if common_name and row.name.strip() == common_name),
            newest,
        )
        pub_name = common_name
        pub_city = location_row.city or None
        cache_key = location_row.cache_key
        lat = location_row.lat
        lng = location_row.lng

    return {
        "id": stable_id,
        "account": FriendProfileSerializer(
            newest.account,
            context=profile_context,
        ).data,
        "is_mine": newest.account_id == viewer.id,
        "place_context": place_context,
        "pub_name": pub_name,
        "pub_city": pub_city,
        "cache_key": cache_key,
        "lat": lat,
        "lng": lng,
        "started_at": min(row.drank_at for row in rows),
        "ended_at": max(row.drank_at for row in rows),
        "total": len(rows),
        "beer_count": drink_type_counts[DrinkLog.DrinkType.BEER],
        "wine_count": drink_type_counts[DrinkLog.DrinkType.WINE],
        "soft_drink_count": drink_type_counts[DrinkLog.DrinkType.SOFT_DRINK],
        "shot_count": drink_type_counts[DrinkLog.DrinkType.SHOT],
        "items": items,
    }


class FriendDrinkFeedView(APIView):
    """GET /v1/friends/drink-feed — automatic grouped party drink history."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        serializer = FriendDrinkFeedQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data

        blocked_ids = _blocked_account_ids(request.user)
        friend_ids = set(_accepted_friend_ids(request.user))
        friend_ids.difference_update(blocked_ids)

        rows = (
            DrinkLog.objects.filter(is_suspect=False)
            .filter(
                Q(account=request.user)
                | Q(
                    account_id__in=friend_ids,
                    account__status=Account.Status.ACTIVE,
                    account__ghost_mode=False,
                    account__share_drinks_with_parta=True,
                )
            )
            .select_related("account")
        )

        cursor = data.get("cursor") or ""
        if cursor:
            try:
                cursor_drank_at, cursor_id = _decode_friend_drink_feed_cursor(cursor)
            except ValueError:
                return Response(
                    {"cursor": ["Invalid cursor."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            rows = rows.filter(
                Q(drank_at__lt=cursor_drank_at) | Q(drank_at=cursor_drank_at, id__lt=cursor_id)
            )

        limit = data["limit"]
        raw_limit = min(limit * 25, 600)
        fetched = list(rows.order_by("-drank_at", "-id")[: raw_limit + 1])
        has_more_raw = len(fetched) > raw_limit
        raw_page = fetched[:raw_limit]

        grouped: dict[tuple[int, date, str], list[DrinkLog]] = defaultdict(list)
        for row in raw_page:
            grouped[_friend_drink_session_key(row)].append(row)

        # The oldest raw group can continue beyond the bounded scan. Defer it
        # until the next cursor page instead of exposing a knowingly partial
        # session.
        if has_more_raw and raw_page:
            grouped.pop(_friend_drink_session_key(raw_page[-1]), None)

        ordered_groups = sorted(
            grouped.values(),
            key=lambda group: (group[0].drank_at, group[0].id),
            reverse=True,
        )
        selected_groups = ordered_groups[:limit]
        has_more = has_more_raw or len(ordered_groups) > limit

        cursor_anchor = None
        if has_more:
            selected_rows = [row for group in selected_groups for row in group]
            if selected_rows:
                cursor_anchor = min(
                    selected_rows,
                    key=lambda row: (row.drank_at, row.id),
                )
            elif raw_page:
                cursor_anchor = raw_page[-1]

        profile_context = _friend_profile_context(request)
        return Response(
            {
                "results": [
                    _friend_drink_session_payload(
                        group,
                        viewer=request.user,
                        profile_context=profile_context,
                    )
                    for group in selected_groups
                ],
                "next_cursor": (
                    _encode_friend_drink_feed_cursor(cursor_anchor)
                    if cursor_anchor is not None
                    else None
                ),
            },
            status=status.HTTP_200_OK,
        )


_FRIEND_SUGGESTION_CANDIDATE_LIMIT = 100
_FRIEND_SUGGESTION_LIMIT = 5


def _friend_suggestion_payloads(
    viewer: Account,
    profiles,
    *,
    request: Request,
) -> list[dict]:
    """Rank bounded suggestions from the accepted-friend graph only."""

    candidates = list(
        profiles.order_by("-last_seen_at", "nickname", "display_name", "id")[
            :_FRIEND_SUGGESTION_CANDIDATE_LIMIT
        ]
    )
    if not candidates:
        return []

    candidate_ids = {account.id for account in candidates}
    viewer_friend_ids = (
        Friendship.objects.filter(
            status=Friendship.Status.ACCEPTED,
        )
        .filter(Q(requester=viewer) | Q(recipient=viewer))
        .annotate(
            friend_id=Case(
                When(requester=viewer, then=F("recipient_id")),
                default=F("requester_id"),
            )
        )
        .values("friend_id")
    )
    # Aggregate each edge direction in SQL. Even a pathological social graph
    # therefore materializes at most two rows per bounded candidate, not every
    # shared-friend edge.
    mutual_friend_counts: dict[int, int] = defaultdict(int)
    outgoing_mutuals = (
        Friendship.objects.filter(
            status=Friendship.Status.ACCEPTED,
            requester_id__in=candidate_ids,
            recipient_id__in=Subquery(viewer_friend_ids),
        )
        .values("requester_id")
        .annotate(mutual_count=Count("recipient_id", distinct=True))
    )
    for row in outgoing_mutuals:
        mutual_friend_counts[row["requester_id"]] += row["mutual_count"]
    incoming_mutuals = (
        Friendship.objects.filter(
            status=Friendship.Status.ACCEPTED,
            recipient_id__in=candidate_ids,
            requester_id__in=Subquery(viewer_friend_ids),
        )
        .values("recipient_id")
        .annotate(mutual_count=Count("requester_id", distinct=True))
    )
    for row in incoming_mutuals:
        mutual_friend_counts[row["recipient_id"]] += row["mutual_count"]

    serialized = FriendProfileSerializer(
        candidates,
        many=True,
        context=_friend_profile_context(request),
    ).data
    ranked: list[tuple[tuple[int, int], dict]] = []
    for index, (account, profile) in enumerate(zip(candidates, serialized, strict=True)):
        mutual_count = mutual_friend_counts.get(account.id, 0)
        if not mutual_count:
            continue
        payload = dict(profile)
        payload["suggestion_reason"] = {
            "kind": "mutual_friends",
            "count": mutual_count,
        }
        # Never derive non-friend discovery from private visit or drink rows.
        # The one narrow exception is FriendTableView: both sides opt in for a
        # few minutes, and it returns profiles only, never the pub or the visit.
        rank = (mutual_count, -index)
        ranked.append((rank, payload))

    ranked.sort(key=lambda item: item[0], reverse=True)
    return [payload for _rank, payload in ranked[:_FRIEND_SUGGESTION_LIMIT]]


class FriendSearchView(APIView):
    """GET /v1/friends/search?q=nick — public profile lookup for adding friends."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def get(self, request: Request) -> Response:
        serializer = FriendSearchQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        q = serializer.validated_data["q"]
        suggestions = serializer.validated_data["suggest"]
        normalized_q = q.casefold()
        profiles = (
            Account.objects.filter(
                status=Account.Status.ACTIVE,
                is_public=True,
                ghost_mode=False,
            )
            .exclude(pk=request.user.pk)
            # A block (either direction) hides both parties from search.
            .exclude(pk__in=_blocked_account_ids(request.user))
        )
        if suggestions:
            related_ids = Friendship.objects.filter(
                Q(requester=request.user) | Q(recipient=request.user),
                status__in=(Friendship.Status.PENDING, Friendship.Status.ACCEPTED),
            ).values_list("requester_id", "recipient_id")
            excluded_ids = {
                account_id
                for pair in related_ids
                for account_id in pair
                if account_id != request.user.pk
            }
            suggestion_payloads = _friend_suggestion_payloads(
                request.user,
                profiles.exclude(pk__in=excluded_ids).exclude(
                    Q(nickname__isnull=True) | Q(nickname="")
                ),
                request=request,
            )
            return Response(
                {"results": suggestion_payloads},
                status=status.HTTP_200_OK,
            )
        else:
            profiles = (
                profiles.annotate(normalized_nickname=Lower("nickname"))
                .filter(Q(nickname__icontains=q) | Q(display_name__icontains=q))
                .annotate(
                    search_rank=Case(
                        When(normalized_nickname=normalized_q, then=Value(0)),
                        When(normalized_nickname__startswith=normalized_q, then=Value(1)),
                        When(display_name__iexact=q, then=Value(2)),
                        When(display_name__istartswith=q, then=Value(3)),
                        default=Value(4),
                    )
                )
                .order_by("search_rank", "normalized_nickname", "display_name")[:20]
            )
        return Response(
            {
                "results": FriendProfileSerializer(
                    profiles,
                    many=True,
                    context=_friend_profile_context(request),
                ).data
            },
            status=status.HTTP_200_OK,
        )


_FRIEND_TABLE_PEOPLE_LIMIT = 20
_FRIEND_TABLE_VISIT_SCAN_LIMIT = 200
# Phone clock skew and a short offline delay still count as the current visit.
_FRIEND_TABLE_LATE_VISIT_GRACE = timedelta(minutes=5)


def _friend_table_visits(now: datetime):
    """Each account's table visit: its newest visit on the server, if still open.

    The pick happens before any closed/recency filter. Filtering first would let
    one account plant visits in many pubs, wait once, then close or backdate the
    newest and fall back to an older one somewhere else. Client timestamps only
    decide whether the pinned visit still counts (same window as
    ``_friend_presence_slice``), never which visit is pinned. A visit whose last
    beer is older than the server's first sight of it arrived late from an
    offline queue: it is history, not where the account sits now.
    """

    cutoff = now - timedelta(minutes=settings.FRIEND_PRESENCE_WINDOW_MINUTES)
    newest_id = (
        PubVisit.objects.filter(account_id=OuterRef("account_id"))
        .order_by("-created_at", "-id")
        .values("id")[:1]
    )
    return (
        PubVisit.objects.filter(closed_at__isnull=True)
        .filter(Q(ended_at__gte=cutoff) | Q(started_at__gte=cutoff))
        .annotate(last_seen_at=Coalesce("ended_at", "started_at"))
        .filter(last_seen_at__gte=cutoff)
        .filter(
            Q(ended_at__isnull=True)
            | Q(ended_at__gte=F("created_at") - _FRIEND_TABLE_LATE_VISIT_GRACE)
        )
        .annotate(newest_id=Subquery(newest_id))
        .filter(id=F("newest_id"))
        .order_by("-created_at", "-id")
    )


_COORDINATE_PUB_ID = re.compile(r"^mapy:-?\d+(\.\d+)?,-?\d+(\.\d+)?$")


def _same_table_pub(a: PubVisit, b: PubVisit) -> bool:
    """Whether two visits in one geohash cell are the same business.

    Mirrors ``isSamePubRecord`` in the app: equal provider ids match, two
    different stable ids are two neighbours, and otherwise the names decide.
    """

    if (
        a.external_id
        and a.external_id == b.external_id
        and not _COORDINATE_PUB_ID.match(a.external_id)
    ):
        return True
    stable = [
        bool(value) and not _COORDINATE_PUB_ID.match(value) for value in (a.external_id, b.external_id)
    ]
    if all(stable):
        return False
    return bool(a.name.strip()) and a.name.strip().casefold() == b.name.strip().casefold()


class FriendTableView(APIView):
    """GET/POST/DELETE /v1/friends/table — add people sitting in the same pub.

    The one place where non-friends learn anything derived from a visit row, so
    it is narrow on purpose: both sides must have tapped "show me at the table"
    in the last few minutes, be public, not ghosts, and have had an open visit
    at the same pub for a while (server ``created_at``, never the client clock).
    The payload is profiles only: no pub, place, coordinates, times or counts.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def get(self, request: Request) -> Response:
        return Response(self._payload(request, dj_timezone.now()), status=status.HTTP_200_OK)

    def post(self, request: Request) -> Response:
        now = dj_timezone.now()
        _visit, reason = self._caller_visit(request.user, now)
        if reason is None:
            visible_until = now + timedelta(minutes=settings.FRIEND_TABLE_VISIBLE_MINUTES)
            Account.objects.filter(pk=request.user.pk).update(table_visible_until=visible_until)
            request.user.table_visible_until = visible_until
        return Response(self._payload(request, now), status=status.HTTP_200_OK)

    def delete(self, request: Request) -> Response:
        Account.objects.filter(pk=request.user.pk).update(table_visible_until=None)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @staticmethod
    def _caller_visit(account: Account, now: datetime) -> tuple[PubVisit | None, str | None]:
        if not account.nickname:
            return None, "no_nickname"
        if not account.is_public:
            return None, "private"
        if account.ghost_mode:
            return None, "ghost"
        visit = _friend_table_visits(now).filter(account=account).first()
        if visit is None:
            return None, "no_visit"
        if visit.created_at > now - timedelta(minutes=settings.FRIEND_TABLE_MIN_MINUTES):
            return None, "too_soon"
        return visit, None

    def _payload(self, request: Request, now: datetime) -> dict:
        account = request.user
        visit, reason = self._caller_visit(account, now)
        visible_until = account.table_visible_until
        if reason is not None or visible_until is None or visible_until <= now:
            # Seeing the table requires being visible to it: nobody lurks.
            payload = {
                "eligible": reason is None,
                "reason": reason,
                "visible_until": None,
                "people": [],
            }
            if reason == "too_soon":
                gate_start = _friend_table_visits(now).filter(account=account).first()
                payload["available_at"] = (
                    gate_start.created_at + timedelta(minutes=settings.FRIEND_TABLE_MIN_MINUTES)
                ).isoformat()
            return payload

        excluded_ids = {account.pk, *_blocked_account_ids(account)}
        statuses: dict[int, str] = {}
        cooldown_start = now - timedelta(days=settings.FRIEND_DECLINE_COOLDOWN_DAYS)
        rows = Friendship.objects.filter(Q(requester=account) | Q(recipient=account)).values_list(
            "requester_id", "recipient_id", "status", "responded_at"
        )
        for requester_id, recipient_id, row_status, responded_at in rows:
            outgoing = requester_id == account.pk
            other_id = recipient_id if outgoing else requester_id
            if row_status == Friendship.Status.ACCEPTED:
                excluded_ids.add(other_id)
            elif row_status == Friendship.Status.DECLINED:
                # They said no to me recently: do not put me in front of them again.
                if outgoing and (responded_at is None or responded_at > cooldown_start):
                    excluded_ids.add(other_id)
            elif row_status == Friendship.Status.PENDING:
                statuses[other_id] = "outgoing" if outgoing else "incoming"

        visits = list(
            _friend_table_visits(now)
            .filter(
                cache_key=visit.cache_key,
                created_at__lte=now - timedelta(minutes=settings.FRIEND_TABLE_MIN_MINUTES),
                account__status=Account.Status.ACTIVE,
                account__is_public=True,
                account__ghost_mode=False,
                account__nickname__isnull=False,
                account__table_visible_until__gt=now,
            )
            .exclude(account__nickname="")
            .exclude(account_id__in=excluded_ids)
            .select_related("account")[:_FRIEND_TABLE_VISIT_SCAN_LIMIT]
        )
        people_accounts: list[Account] = []
        seen: set[int] = set()
        for row in visits:
            if row.account_id in seen or not _same_table_pub(visit, row):
                continue
            seen.add(row.account_id)
            people_accounts.append(row.account)
            if len(people_accounts) >= _FRIEND_TABLE_PEOPLE_LIMIT:
                break

        profiles = FriendProfileSerializer(
            people_accounts, many=True, context=_friend_profile_context(request)
        ).data
        people = [
            {**profile, "friendship_status": statuses.get(person.pk, "none")}
            for person, profile in zip(people_accounts, profiles, strict=True)
        ]
        return {
            "eligible": True,
            "reason": None,
            "visible_until": visible_until.isoformat(),
            "people": people,
        }


def _leaderboard_period_start(period: str, now=None) -> tuple[datetime | None, datetime | None]:
    """Return (local Prague period_start for the wire, UTC start for DB filters)."""

    if period == "all":
        return None, None
    local_now = dj_timezone.localtime(now or dj_timezone.now(), PRAGUE_TZ)
    if period == "week":
        start_date = local_now.date() - timedelta(days=local_now.weekday())
    elif period == "month":
        start_date = local_now.date().replace(day=1)
    else:
        start_date = date(local_now.year, 1, 1)
    local_start = datetime.combine(start_date, datetime.min.time(), tzinfo=PRAGUE_TZ)
    return local_start, local_start.astimezone(UTC)


def _leaderboard_cache_key(category: str, period: str, period_start: datetime | None) -> str:
    marker = period_start.isoformat() if period_start is not None else "all"
    return f"v1:leaderboards:abuse-v4:{category}:{period}:{marker}"


def _leaderboard_account_queryset():
    return (
        Account.objects.filter(
            status=Account.Status.ACTIVE,
            is_public=True,
            nickname__isnull=False,
            excluded_from_leaderboards=False,
        )
        .exclude(nickname="")
        .order_by()
    )


def _countable_beer_drinks():
    return DrinkLog.objects.filter(
        is_suspect=False,
        drink_type=DrinkLog.DrinkType.BEER,
    )


def _leaderboard_drinking_day():
    if connection.vendor == "postgresql":
        # Convert before subtracting so DST keeps the local 04:00 boundary.
        local_time = Func(
            Value("Europe/Prague"), F("drank_at"),
            function="timezone", output_field=DateTimeField(),
        )
        return Cast(local_time - timedelta(hours=4), output_field=DateField())
    # Decide in local wall time so DST never moves the 04:00 boundary.
    local_date = TruncDate("drank_at", tzinfo=PRAGUE_TZ)
    return Case(
        When(
            LessThan(ExtractHour("drank_at", tzinfo=PRAGUE_TZ), 4),
            then=Cast(local_date - timedelta(days=1), output_field=DateField()),
        ),
        default=local_date,
        output_field=DateField(),
    )


def _leaderboard_drinking_day_key():
    return Concat(
        Cast("account_id", TextField()), Value(":"),
        Cast(_leaderboard_drinking_day(), TextField()),
        output_field=TextField(),
    )


def _leaderboard_red_beer_days(
    period_start_utc: datetime | None,
    *,
    account_id: int | None = None,
    account_ids: list[int] | None = None,
):
    """Beer days that are too implausible for the public competition."""

    qs = DrinkLog.objects.filter(drink_type=DrinkLog.DrinkType.BEER)
    if account_id is not None:
        qs = qs.filter(account_id=account_id)
    if account_ids is not None:
        qs = qs.filter(account_id__in=account_ids)
    if period_start_utc is not None:
        context_start = drinking_day_bounds(period_start_utc)[0]
        qs = qs.filter(drank_at__gte=context_start)
    return (
        qs.annotate(leaderboard_day_key=_leaderboard_drinking_day_key())
        .values("leaderboard_day_key")
        .annotate(
            raw_beers=Count("id"),
            burst_beers=Count("id", filter=Q(suspect_reason="burst")),
        )
        .filter(
            Q(raw_beers__gte=settings.LEADERBOARD_BEER_RED_DAY)
            | Q(burst_beers__gte=settings.LEADERBOARD_BEER_RED_BURSTS)
        )
        .order_by()
    )


def _leaderboard_countable_beer_drinks(
    period_start_utc: datetime | None,
    *,
    account_id: int | None = None,
    account_ids: list[int] | None = None,
):
    # A bad day excludes only that account's day, not its entire history.
    # The non-null account/date key lets the database compute red days once,
    # without a correlated aggregate for each drink. Both backends support it.
    red_days = (
        _leaderboard_red_beer_days(period_start_utc, account_id=account_id, account_ids=account_ids)
        .values("leaderboard_day_key")
    )
    qs = (
        _countable_beer_drinks()
        .alias(leaderboard_day_key=_leaderboard_drinking_day_key())
        .exclude(leaderboard_day_key__in=Subquery(red_days))
    )
    if account_id is not None:
        qs = qs.filter(account_id=account_id)
    if account_ids is not None:
        qs = qs.filter(account_id__in=account_ids)
    if period_start_utc is not None:
        qs = qs.filter(drank_at__gte=period_start_utc)
    return qs


def _leaderboard_drink_scores(period_start_utc: datetime | None) -> dict[int, int]:
    qs = _leaderboard_countable_beer_drinks(period_start_utc).filter(
        account__in=_leaderboard_account_queryset(),
    )
    rows = (
        qs.values("account_id")
        .annotate(score=Count("id"))
        .filter(score__gt=0)
        .order_by("-score", "account__created_at", "account_id")[:GLOBAL_LEADERBOARD_CACHE_ROWS]
    )
    return {row["account_id"]: int(row["score"]) for row in rows}


def _leaderboard_pub_scores_cte(
    period_start_utc: datetime | None,
    blocked_ids: set[int] | None = None,
) -> tuple[str, list]:
    visit_time = " AND v.started_at >= %s" if period_start_utc is not None else ""
    drink_time = " AND d.drank_at >= %s" if period_start_utc is not None else ""
    params: list = []
    if period_start_utc is not None:
        params.extend([period_start_utc, period_start_utc])
    params.append(Account.Status.ACTIVE)
    blocked_sql = ""
    if blocked_ids:
        placeholders = ", ".join(["%s"] * len(blocked_ids))
        blocked_sql = f" AND a.id NOT IN ({placeholders})"
        params.extend(sorted(blocked_ids))
    return (
        f"""
        WITH unique_pubs AS (
            SELECT v.account_id, v.cache_key
            FROM pubs_pubvisit v
            WHERE v.cache_key IS NOT NULL AND v.cache_key <> ''{visit_time}
            UNION
            SELECT d.account_id, d.cache_key
            FROM pubs_drinklog d
            WHERE d.cache_key IS NOT NULL AND d.cache_key <> ''
              AND d.is_suspect = FALSE{drink_time}
        ), scores AS (
            SELECT u.account_id, COUNT(*) AS score, a.created_at AS created_at
            FROM unique_pubs u
            JOIN pubs_account a ON a.id = u.account_id
            WHERE a.status = %s AND a.is_public = TRUE
              AND a.excluded_from_leaderboards = FALSE
              AND a.nickname IS NOT NULL AND TRIM(a.nickname) <> ''{blocked_sql}
            GROUP BY u.account_id, a.created_at
        )
        """,
        params,
    )


def _leaderboard_pub_scores(period_start_utc: datetime | None) -> dict[int, int]:
    cte, params = _leaderboard_pub_scores_cte(period_start_utc)
    with connection.cursor() as cursor:
        cursor.execute(
            cte + " SELECT account_id, score FROM scores "
            "ORDER BY score DESC, created_at, account_id LIMIT %s",
            [*params, GLOBAL_LEADERBOARD_CACHE_ROWS],
        )
        return {int(account_id): int(score) for account_id, score in cursor.fetchall()}


def _leaderboard_mapper_scores() -> dict[int, int]:
    qs = AccountUsageStats.objects.filter(
        account__in=_leaderboard_account_queryset(),
        mapper_xp__gt=0,
    )
    return {
        account_id: int(score)
        for account_id, score in qs.order_by(
            "-mapper_xp", "account__created_at", "account_id"
        ).values_list("account_id", "mapper_xp")[:GLOBAL_LEADERBOARD_CACHE_ROWS]
    }


def _leaderboard_total_ranked(category: str, period_start_utc: datetime | None) -> int:
    if category == "pubs":
        cte, params = _leaderboard_pub_scores_cte(period_start_utc)
        with connection.cursor() as cursor:
            cursor.execute(cte + " SELECT COUNT(*) FROM scores", params)
            return int(cursor.fetchone()[0])
    if category == "mapper":
        return AccountUsageStats.objects.filter(
            account__in=_leaderboard_account_queryset(),
            mapper_xp__gt=0,
        ).count()
    qs = _leaderboard_countable_beer_drinks(period_start_utc).filter(
        account__in=_leaderboard_account_queryset(),
    )
    return qs.values("account_id").annotate(score=Count("id")).filter(score__gt=0).count()


def _leaderboard_score_map(
    category: str,
    period_start_utc: datetime | None,
) -> dict[int, int]:
    if category == "beers":
        return _leaderboard_drink_scores(period_start_utc)
    if category == "pubs":
        return _leaderboard_pub_scores(period_start_utc)
    return _leaderboard_mapper_scores()


def _leaderboard_account_score(
    account: Account,
    category: str,
    period_start_utc: datetime | None,
) -> int:
    if account.excluded_from_leaderboards:
        return 0
    if category == "beers":
        return _leaderboard_countable_beer_drinks(period_start_utc, account_id=account.pk).count()
    if category == "pubs":
        visits = PubVisit.objects.filter(account=account).exclude(cache_key="")
        drinks = DrinkLog.objects.filter(
            account=account,
            is_suspect=False,
            cache_key__isnull=False,
        ).exclude(cache_key="")
        if period_start_utc is not None:
            visits = visits.filter(started_at__gte=period_start_utc)
            drinks = drinks.filter(drank_at__gte=period_start_utc)
        return (
            visits.order_by()
            .values_list("cache_key")
            .union(drinks.order_by().values_list("cache_key"))
            .count()
        )
    stats = getattr(account, "usage_stats", None)
    return int(getattr(stats, "mapper_xp", 0) or 0)


def _leaderboard_is_eligible(account: Account) -> bool:
    return (
        account.status == Account.Status.ACTIVE
        and account.is_public
        and not account.excluded_from_leaderboards
        and bool((account.nickname or "").strip())
    )


def _leaderboard_rank_for_score(
    account: Account,
    category: str,
    period_start_utc: datetime | None,
    score: int,
    blocked_ids: set[int],
) -> int:
    if category == "pubs":
        cte, params = _leaderboard_pub_scores_cte(period_start_utc, blocked_ids)
        with connection.cursor() as cursor:
            cursor.execute(
                cte
                + """
                SELECT COUNT(*) FROM scores
                WHERE score > %s
                   OR (score = %s AND created_at < %s)
                   OR (score = %s AND created_at = %s AND account_id < %s)
                """,
                [
                    *params,
                    score,
                    score,
                    account.created_at,
                    score,
                    account.created_at,
                    account.id,
                ],
            )
            return int(cursor.fetchone()[0]) + 1

    tie_filter = (
        Q(score__gt=score)
        | Q(
            score=score,
            account__created_at__lt=account.created_at,
        )
        | Q(
            score=score,
            account__created_at=account.created_at,
            account_id__lt=account.id,
        )
    )
    if category == "mapper":
        queryset = AccountUsageStats.objects.filter(
            account__in=_leaderboard_account_queryset(),
            mapper_xp__gt=0,
        ).annotate(score=F("mapper_xp"))
    else:
        queryset = _leaderboard_countable_beer_drinks(period_start_utc).filter(
            account__in=_leaderboard_account_queryset(),
        )
        queryset = queryset.values("account_id", "account__created_at").annotate(score=Count("id"))
    if blocked_ids:
        queryset = queryset.exclude(account_id__in=blocked_ids)
    return queryset.filter(tie_filter).count() + 1


def _build_global_leaderboard_cache(
    category: str,
    period: str,
    period_start: datetime | None,
    period_start_utc: datetime | None,
) -> dict:
    generated_at = dj_timezone.localtime(dj_timezone.now(), PRAGUE_TZ)
    score_by_account = _leaderboard_score_map(category, period_start_utc)
    accounts_by_id = {
        account.id: account
        for account in _leaderboard_account_queryset()
        .filter(id__in=score_by_account.keys())
        .only(
            "id",
            "public_id",
            "nickname",
            "display_name",
            "avatar",
            "is_public",
            "created_at",
            "last_seen_at",
        )
    }
    ranked = [
        {
            "account": account,
            "score": score,
        }
        for account_id, score in score_by_account.items()
        if score > 0 and (account := accounts_by_id.get(account_id)) is not None
    ]
    ranked.sort(key=lambda row: (-row["score"], row["account"].created_at, row["account"].id))

    rows = []
    for rank, row in enumerate(ranked[:GLOBAL_LEADERBOARD_CACHE_ROWS], start=1):
        account = row["account"]
        rows.append(
            {
                "rank": rank,
                "score": int(row["score"]),
                "account_pk": account.id,
                "account": dict(FriendProfileSerializer(account).data),
            }
        )
    return {
        "total_ranked": _leaderboard_total_ranked(category, period_start_utc),
        "generated_at": generated_at.isoformat(),
        "period_start": period_start.isoformat() if period_start is not None else None,
        "rows": rows,
    }


def _leaderboard_me_payload(
    request: Request,
    category: str,
    period_start_utc: datetime | None,
    rows: list[dict],
    blocked_ids: set[int],
) -> dict:
    me = request.user
    # The viewer's own score and rank stay live while the table rows are cached.
    score = _leaderboard_account_score(me, category, period_start_utc)
    rank = None
    if score > 0:
        rank = _leaderboard_rank_for_score(
            me,
            category,
            period_start_utc,
            score,
            blocked_ids,
        )
    return {
        "rank": rank,
        "score": score,
        "listed": any(row["account_pk"] == me.id for row in rows),
        "eligible": _leaderboard_is_eligible(me),
    }


class LeaderboardsView(APIView):
    """GET /v1/leaderboards — cached global public leaderboards."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        serializer = LeaderboardQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(
                {
                    "detail": gettext("Neplatné parametry žebříčku."),
                    "code": "invalid_params",
                    "errors": serializer.errors,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        category = serializer.validated_data["category"]
        period = serializer.validated_data["period"]
        limit = serializer.validated_data["limit"]
        cursor = serializer.validated_data.get("cursor", 0)
        period_start, period_start_utc = _leaderboard_period_start(period)
        cache_key = _leaderboard_cache_key(category, period, period_start)
        cached = default_cache.get(cache_key)
        if cached is None:
            cached = _build_global_leaderboard_cache(
                category,
                period,
                period_start,
                period_start_utc,
            )
            default_cache.set(cache_key, cached, GLOBAL_LEADERBOARD_CACHE_TTL)

        blocked_ids = _blocked_account_ids(request.user)
        friend_ids = set(_accepted_friend_ids(request.user))
        annotated_rows = []
        for row in cached["rows"]:
            if row["account_pk"] in blocked_ids:
                continue
            account = dict(row["account"])
            if account.get("avatar_url"):
                account["avatar_url"] = request.build_absolute_uri(account["avatar_url"])
            annotated_rows.append(
                {
                    "rank": row["rank"],
                    "score": row["score"],
                    "is_me": row["account_pk"] == request.user.id,
                    "is_friend": row["account_pk"] in friend_ids,
                    "account": account,
                    "account_pk": row["account_pk"],
                }
            )
        page_rows = [row for row in annotated_rows if row["rank"] > cursor]
        entries = page_rows[:limit]
        has_more = len(page_rows) > limit
        me_payload = _leaderboard_me_payload(
            request,
            category,
            period_start_utc,
            entries,
            blocked_ids,
        )
        for row in entries:
            row.pop("account_pk", None)

        return Response(
            {
                "category": category,
                "period": period,
                "period_start": cached["period_start"],
                "generated_at": cached["generated_at"],
                "total_ranked": cached["total_ranked"],
                "entries": entries,
                "next_cursor": entries[-1]["rank"] if has_more and entries else None,
                "truncated": cached["total_ranked"] > len(cached["rows"]),
                "me": me_payload,
            },
            status=status.HTTP_200_OK,
        )


class FriendRequestView(APIView):
    """POST /v1/friends/requests — send a friend request by id, nickname or invite code."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def post(self, request: Request) -> Response:
        serializer = FriendRequestCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        now = dj_timezone.now()
        target_query = Account.objects.filter(status=Account.Status.ACTIVE)

        # An invite code is the QR / deep-link growth path: it carries no PII, so
        # the inviter is resolved server-side and the is_public gate is bypassed
        # (minting a code IS explicit consent to be added).
        via_invite = bool(data.get("invite_code"))
        if via_invite:
            code_row = (
                FriendInviteCode.objects.select_related("account")
                .filter(code=data["invite_code"])
                .first()
            )
            if code_row is None:
                return Response(
                    {"detail": gettext("Pozvánku neznám."), "code": "invite_invalid"},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if code_row.revoked or code_row.expires_at <= now:
                return Response(
                    {"detail": gettext("Pozvánka už vypršela."), "code": "invite_expired"},
                    status=status.HTTP_404_NOT_FOUND,
                )
            target = code_row.account if _is_active_account(code_row.account) else None
            if target is None:
                return Response(
                    {"detail": gettext("Pozvánku neznám."), "code": "invite_invalid"},
                    status=status.HTTP_404_NOT_FOUND,
                )
        elif data.get("target_account_id"):
            target = target_query.filter(public_id=data["target_account_id"]).first()
            if target is None:
                alias = (
                    AccountIdentityAlias.objects.select_related("account")
                    .filter(
                        public_id=data["target_account_id"],
                        account__status=Account.Status.ACTIVE,
                    )
                    .first()
                )
                target = alias.account if alias is not None else None
        else:
            target = target_query.filter(nickname__iexact=data["nickname"]).first()

        # A block in either direction hides the target completely.
        if target is not None and target.pk in _blocked_account_ids(request.user):
            target = None

        if not via_invite and (
            target is None
            or (not target.is_public and target.pk not in _accepted_friend_ids(request.user))
        ):
            return Response(
                {"detail": gettext("Profil se nepodařilo najít."), "code": "profile_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if via_invite and target is None:
            return Response(
                {"detail": gettext("Profil se nepodařilo najít."), "code": "profile_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if target.pk == request.user.pk:
            return Response(
                {
                    "detail": gettext("Sám sobě žádost neposílej. To by bylo moc smutné."),
                    "code": "self_request",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        pending_push: tuple[int, str, str, dict] | None = None
        optimistic_target_id = target.pk
        optimistic_target_public_id = target.public_id
        try:
            with transaction.atomic():
                # Serialize both A→B and B→A attempts through the same account
                # locks so two simultaneous requests cannot create mirrored rows.
                locked_accounts = {
                    account.pk: account
                    for account in Account.objects.select_for_update()
                    .filter(pk__in=sorted([request.user.pk, optimistic_target_id]))
                    .order_by("pk")
                }
                requester = locked_accounts.get(request.user.pk)
                target = locked_accounts.get(optimistic_target_id)
                if requester is None or requester.status != Account.Status.ACTIVE:
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                if target is None:
                    identity_moved = AccountIdentityAlias.objects.filter(
                        public_id=optimistic_target_public_id,
                        account__status=Account.Status.ACTIVE,
                    ).exists()
                    if identity_moved:
                        return Response(
                            {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                            status=status.HTTP_409_CONFLICT,
                        )
                    return Response(
                        {"detail": gettext("Profil se nepodařilo najít."), "code": "profile_not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                if target.status != Account.Status.ACTIVE:
                    return Response(
                        {"detail": gettext("Profil se nepodařilo najít."), "code": "profile_not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                # Search/invite resolution happened before these Account locks.
                # A block or privacy change that committed while this request
                # waited must win before any relationship or notification is
                # created.
                if FriendBlock.objects.filter(
                    Q(blocker=requester, blocked=target)
                    | Q(blocker=target, blocked=requester)
                ).exists():
                    return Response(
                        {"detail": gettext("Profil se nepodařilo najít."), "code": "profile_not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                already_friends = Friendship.objects.filter(
                    Q(requester=requester, recipient=target)
                    | Q(requester=target, recipient=requester),
                    status=Friendship.Status.ACCEPTED,
                ).exists()
                if not via_invite and not target.is_public and not already_friends:
                    return Response(
                        {"detail": gettext("Profil se nepodařilo najít."), "code": "profile_not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                request.user = requester
                reverse = (
                    Friendship.objects.select_for_update()
                    .filter(requester=target, recipient=requester)
                    .first()
                )
                if reverse is not None:
                    if reverse.status != Friendship.Status.ACCEPTED:
                        reverse.status = Friendship.Status.ACCEPTED
                        reverse.responded_at = now
                        reverse.save(update_fields=["status", "responded_at", "updated_at"])
                        title = LocalizedText(gettext_lazy("Žádost přijata"))
                        body = LocalizedText(
                            gettext_lazy("%(name)s si tě přidal mezi kamarády."),
                            {"name": _friend_display_name(requester)},
                        )
                        _create_friend_notification(
                            recipient=target,
                            actor=requester,
                            kind=FriendNotification.Kind.FRIEND_ACCEPTED,
                            title=title,
                            body=body,
                            friendship=reverse,
                        )
                        push_data = {
                            "kind": "friend_accepted",
                            "friendship_id": str(reverse.public_id),
                        }
                        transaction.on_commit(
                            lambda: _dispatch_friend_push([target.id], title, body, push_data)
                        )
                    return Response(
                        FriendshipSerializer(
                            reverse, context=_friend_profile_context(request)
                        ).data,
                        status=status.HTTP_200_OK,
                    )

                # Minting an invite code IS the consent, so redeeming one is not
                # a request anybody has to approve: the inviter already said yes
                # by handing the code over. Leaving it PENDING would park the
                # scanner in a waiting room the app no longer has a door to.
                initial_status = (
                    Friendship.Status.ACCEPTED if via_invite else Friendship.Status.PENDING
                )
                friendship, created = Friendship.objects.select_for_update().get_or_create(
                    requester=requester,
                    recipient=target,
                    defaults={
                        "status": initial_status,
                        "responded_at": now if via_invite else None,
                    },
                )
                if not created and via_invite and friendship.status == Friendship.Status.PENDING:
                    friendship.status = Friendship.Status.ACCEPTED
                    friendship.responded_at = now
                    friendship.save(update_fields=["status", "responded_at", "updated_at"])
                    created = True
                if not created and friendship.status == Friendship.Status.DECLINED:
                    # Anti-harassment: a declined request may NOT silently re-open
                    # (and re-notify the decliner) during the cooldown window. We
                    # return 2xx (so old apps show "sent") but leave the row
                    # DECLINED and add cooldown_until for new clients; only after
                    # the window does it flip back to PENDING and notify afresh.
                    cooldown = timedelta(days=settings.FRIEND_DECLINE_COOLDOWN_DAYS)
                    responded_at = friendship.responded_at
                    if responded_at is not None and now - responded_at < cooldown:
                        payload = FriendshipSerializer(
                            friendship, context=_friend_profile_context(request)
                        ).data
                        payload["cooldown_until"] = (responded_at + cooldown).isoformat()
                        return Response(payload, status=status.HTTP_200_OK)
                    friendship.status = initial_status
                    friendship.responded_at = now if via_invite else None
                    friendship.save(update_fields=["status", "responded_at", "updated_at"])
                    created = True
                # An already-accepted row is a no-op; a freshly created one is not,
                # even though an invite redemption arrives accepted — it still owes
                # the inviter a notification below.
                if not created and friendship.status == Friendship.Status.ACCEPTED:
                    return Response(
                        FriendshipSerializer(
                            friendship, context=_friend_profile_context(request)
                        ).data,
                        status=status.HTTP_200_OK,
                    )

                if created:
                    # Create the notification while both identities are still
                    # locked. A concurrent login merge must not turn the actor
                    # or recipient FK into a stale post-commit write.
                    if via_invite:
                        title = LocalizedText(gettext_lazy("Máš nového parťáka"))
                        body = LocalizedText(
                            gettext_lazy("%(name)s je v partě přes tvůj kód."),
                            {"name": _friend_display_name(requester)},
                        )
                        kind = FriendNotification.Kind.FRIEND_ACCEPTED
                        push_kind = "friend_accepted"
                    else:
                        title = LocalizedText(gettext_lazy("Nový kámoš na pivo?"))
                        body = LocalizedText(
                            gettext_lazy("%(name)s si tě chce přidat mezi kamarády."),
                            {"name": _friend_display_name(requester)},
                        )
                        kind = FriendNotification.Kind.FRIEND_REQUEST
                        push_kind = "friend_request"
                    _create_friend_notification(
                        recipient=target,
                        actor=requester,
                        kind=kind,
                        title=title,
                        body=body,
                        friendship=friendship,
                    )
                    pending_push = (
                        target.id,
                        title,
                        body,
                        {
                            "kind": push_kind,
                            "friendship_id": str(friendship.public_id),
                        },
                    )
                payload = FriendshipSerializer(
                    friendship,
                    context=_friend_profile_context(request),
                ).data
                response_status = (
                    status.HTTP_201_CREATED if created else status.HTTP_200_OK
                )
        except Exception as exc:  # noqa: BLE001
            logger.error("friends: request create failed: %s", exc, exc_info=True)
            return _internal_error()

        if pending_push is not None:
            recipient_id, title, body, push_data = pending_push
            _dispatch_friend_push([recipient_id], title, body, push_data)
        return Response(payload, status=response_status)


class FriendRequestActionView(APIView):
    """POST /v1/friends/requests/<id>/accept|decline."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def post(self, request: Request, request_id, action: str) -> Response:
        friendship = (
            Friendship.objects.select_related("requester", "recipient")
            .filter(public_id=request_id, recipient=request.user)
            .first()
        )
        if friendship is None:
            return Response(
                {"detail": gettext("Žádost neexistuje."), "code": "request_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if action not in {"accept", "decline"}:
            return Response(
                {"detail": gettext("Neznámá akce."), "code": "unknown_action"},
                status=status.HTTP_404_NOT_FOUND,
            )

        now = dj_timezone.now()
        if action == "accept":
            created_notification = friendship.status != Friendship.Status.ACCEPTED
            friendship.status = Friendship.Status.ACCEPTED
            friendship.responded_at = friendship.responded_at or now
            friendship.save(update_fields=["status", "responded_at", "updated_at"])
            if created_notification:
                title = LocalizedText(gettext_lazy("Jde se na pivo"))
                body = LocalizedText(
                    gettext_lazy("%(name)s přijal tvoji žádost."),
                    {"name": _friend_display_name(request.user)},
                )
                _create_friend_notification(
                    recipient=friendship.requester,
                    actor=request.user,
                    kind=FriendNotification.Kind.FRIEND_ACCEPTED,
                    title=title,
                    body=body,
                    friendship=friendship,
                )
                _dispatch_friend_push(
                    [friendship.requester_id],
                    title,
                    body,
                    {"kind": "friend_accepted", "friendship_id": str(friendship.public_id)},
                )
        else:
            friendship.status = Friendship.Status.DECLINED
            friendship.responded_at = now
            friendship.save(update_fields=["status", "responded_at", "updated_at"])

        return Response(
            FriendshipSerializer(friendship, context=_friend_profile_context(request)).data,
            status=status.HTTP_200_OK,
        )


def _published_profile_timeline(
    friend: Account,
    *,
    is_friend: bool,
    now: datetime | None = None,
) -> dict:
    """Fixed-width profile chart over nights the viewer may already see.

    Only aggregate counts leave this helper. Pub names are used transiently to
    deduplicate the count and are never included in the response.
    """

    today = dj_timezone.localtime(now or dj_timezone.now(), PRAGUE_TZ).date()
    current_monday = today - timedelta(days=today.weekday())
    day_starts = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
    week_starts = [current_monday - timedelta(weeks=offset) for offset in range(11, -1, -1)]
    month_starts: list[date] = []
    for offset in range(11, -1, -1):
        absolute = today.year * 12 + today.month - 1 - offset
        month_starts.append(date(absolute // 12, absolute % 12 + 1, 1))

    rows = PublishedNight.objects.filter(
        account=friend,
        is_removed=False,
        drinking_day__gte=month_starts[0],
    )
    if not is_friend or friend.ghost_mode:
        rows = rows.filter(visibility=PublishedNight.Visibility.PUBLIC)
    nights = list(rows.order_by("drinking_day", "id"))

    def empty(period: str) -> dict:
        return {
            "period": period,
            "beers": 0,
            "evenings": 0,
            "distinct_pubs": 0,
            "longest_evening_seconds": None,
            "_pubs": set(),
        }

    day_buckets = {day: empty(day.isoformat()) for day in day_starts}
    week_buckets = {day: empty(day.isoformat()) for day in week_starts}
    month_buckets = {day: empty(day.strftime("%Y-%m")) for day in month_starts}

    def duration_seconds(night: PublishedNight) -> int | None:
        if night.duration_minutes:
            return int(night.duration_minutes) * 60
        duration = night.ended_at - night.started_at
        return int(duration.total_seconds()) if duration > timedelta(0) else None

    def add(bucket: dict, night: PublishedNight) -> None:
        bucket["beers"] += int(night.beer_count)
        bucket["evenings"] += 1
        bucket["_pubs"].update(
            name.strip().casefold()
            for name in night.pub_names
            if isinstance(name, str) and name.strip()
        )
        duration = duration_seconds(night)
        previous = bucket["longest_evening_seconds"]
        if duration is not None and (previous is None or duration > previous):
            bucket["longest_evening_seconds"] = duration

    for night in nights:
        day = night.drinking_day
        monday = day - timedelta(days=day.weekday())
        month = day.replace(day=1)
        for key, buckets in (
            (day, day_buckets),
            (monday, week_buckets),
            (month, month_buckets),
        ):
            if key in buckets:
                add(buckets[key], night)

    def clean(bucket: dict) -> dict:
        bucket = dict(bucket)
        bucket["distinct_pubs"] = len(bucket.pop("_pubs"))
        return bucket

    def window(start: date) -> dict:
        bucket = empty("")
        for night in nights:
            if start <= night.drinking_day <= today:
                add(bucket, night)
        cleaned = clean(bucket)
        cleaned.pop("period")
        return cleaned

    return {
        "days": [clean(bucket) for bucket in day_buckets.values()],
        "weeks": [clean(bucket) for bucket in week_buckets.values()],
        "months": [clean(bucket) for bucket in month_buckets.values()],
        "windows": {
            "week": window(today - timedelta(days=6)),
            "month": window(today - timedelta(days=29)),
            "year": window(month_starts[0]),
        },
    }


def _public_tours(account: Account) -> list[dict]:
    """The author's public Tour de pub copies, newest first; hidden ones never list."""
    from pubs.tours import publication_summary, readable_publications

    return [
        publication_summary(publication)
        for publication in readable_publications().filter(plan__owner=account).order_by("-published_at")[:20]
    ]


class FriendDetailView(APIView):
    """GET/DELETE /v1/friends/<account_id> — friend profile / remove friend or cancel invite."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def get(self, request: Request, account_id) -> Response:
        now = dj_timezone.now()
        friend = Account.objects.filter(public_id=account_id, status=Account.Status.ACTIVE).first()
        blocked_ids = _blocked_account_ids(request.user)
        friendship = None
        if friend is not None and friend.id not in blocked_ids:
            friendship = Friendship.objects.filter(
                Q(requester=request.user, recipient=friend)
                | Q(requester=friend, recipient=request.user)
            ).first()
        is_friend = bool(friendship and friendship.status == Friendship.Status.ACCEPTED)
        can_view_public_profile = bool(
            friend is not None and friend.id not in blocked_ids and friend.is_public
        )
        if friend is None or (not is_friend and not can_view_public_profile):
            return Response(
                {"detail": gettext("Tenhle kámoš tu není."), "code": "friend_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        context = _friend_profile_context(request)
        activity_context = _friend_activity_context(request)
        prefetches = _friend_activity_prefetches()

        friendship_status = "none"
        incoming_request_id = None
        if friendship is not None:
            if friendship.status == Friendship.Status.ACCEPTED:
                friendship_status = "accepted"
            elif friendship.status == Friendship.Status.PENDING:
                if friendship.requester_id == request.user.id:
                    friendship_status = "outgoing_pending"
                else:
                    friendship_status = "incoming_pending"
                    incoming_request_id = str(friendship.public_id)

        shared_evenings = []
        shared_count = 0
        last = None
        streak = {}
        live_activity = None
        plan = None
        latest_beers = []
        if is_friend:
            shared_evenings, shared_dates = _single_friend_shared(request.user, friend)
            shared_count = len(shared_evenings)
            last = shared_evenings[0] if shared_evenings else None
            streak = _party_streak(shared_dates)

            live_activity = (
                _apply_friend_activity_visibility(
                    FriendPubActivity.objects.filter(
                        account=friend,
                        active=True,
                        expires_at__gt=now,
                        kind=FriendPubActivity.Kind.LIVE,
                        account__ghost_mode=False,
                    ),
                    request.user,
                )
                .select_related("account")
                .prefetch_related(*prefetches)
                .order_by("-started_at")
                .first()
            )
            day_start, day_end = _prague_today_bounds(now)
            plan = (
                _apply_friend_activity_visibility(
                    FriendPubActivity.objects.filter(
                        account=friend,
                        active=True,
                        kind=FriendPubActivity.Kind.PLAN,
                        scheduled_for__gte=day_start,
                        scheduled_for__lt=day_end,
                        account__ghost_mode=False,
                    ),
                    request.user,
                )
                .select_related("account")
                .prefetch_related(*prefetches)
                .order_by("scheduled_for")
                .first()
            )
            latest_beers = (
                _beer_checkin_queryset()
                .filter(
                    account=friend,
                    visibility__in=BEER_CHECKIN_SHARED_VISIBILITIES,
                    account__ghost_mode=False,
                )
                .order_by("-checked_in_at", "created_at", "id")[:5]
            )
        public_profile_stats = derive_account_public_stats(friend, is_friend=is_friend)
        from .parta_views import recent_together_with_beers

        return Response(
            {
                "profile": FriendProfileSerializer(friend, context=context).data,
                "is_friend": is_friend,
                "is_following": bool(
                    friend.is_public
                    and Follow.objects.filter(
                        follower=request.user,
                        target=friend,
                    ).exists()
                ),
                "friendship_id": str(friendship.public_id) if is_friend else None,
                "friendship_status": friendship_status,
                "incoming_request_id": incoming_request_id,
                "public_stats": public_profile_stats,
                "published_timeline": _published_profile_timeline(
                    friend,
                    is_friend=is_friend,
                    now=now,
                ),
                "achievements": derive_account_public_achievements(friend, public_profile_stats),
                "badge_progress": derive_account_public_badge_progress(
                    friend, public_profile_stats
                ),
                "public_tours": _public_tours(friend),
                "stats": {
                    "shared_pub_count": shared_count,
                    "nights_together": shared_count,
                    "last_shared_at": last["at"].isoformat() if last else None,
                    "last_pub_name": last["pub_name"] if last else "",
                    "streak_weeks": int(streak.get("current_weeks", 0)),
                    "rituals": _friend_rituals(shared_count),
                },
                "live_activity": (
                    FriendPubActivitySerializer(live_activity, context=activity_context).data
                    if live_activity is not None
                    else None
                ),
                "plan": (
                    FriendPubActivitySerializer(plan, context=activity_context).data
                    if plan is not None
                    else None
                ),
                "recent_together": recent_together_with_beers(
                    request.user, shared_evenings[:3]
                ),
                "latest_beers": BeerCheckInSerializer(
                    latest_beers,
                    many=True,
                    context=_beer_checkin_context(request),
                ).data,
                "blocked": FriendBlock.objects.filter(
                    blocker=request.user, blocked=friend
                ).exists(),
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request: Request, account_id) -> Response:
        friend = Account.objects.filter(public_id=account_id).first()
        if friend is None:
            return Response({"removed": False}, status=status.HTTP_200_OK)
        # Remove an accepted friendship (either direction) OR cancel an outgoing
        # pending request (requester=me). An incoming pending request is left
        # untouched — that is a decline, handled by the request-action endpoint.
        deleted, _ = Friendship.objects.filter(
            Q(
                status=Friendship.Status.ACCEPTED,
            )
            & (
                Q(requester=request.user, recipient=friend)
                | Q(requester=friend, recipient=request.user)
            )
            | Q(
                status=Friendship.Status.PENDING,
                requester=request.user,
                recipient=friend,
            )
        ).delete()
        return Response({"removed": deleted > 0}, status=status.HTTP_200_OK)

# Souboj windows. "all" is unbounded; the query is scoped to two accounts, so
# the row count stays small enough not to need a cap.
DUEL_WINDOWS: dict[str, timedelta | None] = {
    "30d": timedelta(days=30),
    "180d": timedelta(days=180),
    "all": None,
    # The calendar month so far; its start is computed, not a fixed span.
    "month": None,
}
# How many trailing months the head-to-head chart draws. A month with no beer
# still gets a column — without it the stretch reads calmer than it was.
DUEL_SERIES_MONTHS = 6


def _duel_month_starts(today: date, count: int) -> list[date]:
    """The first day of the trailing ``count`` months, oldest first."""

    months: list[date] = []
    year, month = today.year, today.month
    for _ in range(count):
        months.append(date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(months))


def _duel_evening_rows(account_ids: list[int], since):
    """One grouped row per (account, drinking day, pub).

    That triple is the app's definition of an evening, and
    the 04:00 roll matches it. Two things here deliberately do NOT match the
    Výkon screen, so the numbers can differ and that is not a bug:

    * only beers count, because every discipline in the duel is about beer —
      a wine-only night is an evening on Výkon and nothing here;
    * ``is_suspect`` rows are dropped, because these numbers are shown to
      somebody else and the anti-abuse flag exists for exactly that.

    The drinking day also rolls in Europe/Prague rather than in the client's own
    zone (``resolve_stats_timezone``), so a user abroad can see a night land on
    a different day than Výkon puts it. Acceptable while the audience is CZ/SK;
    revisit if that stops being true.

    Grouping in SQL keeps this to one query whatever the window.
    """

    shifted = ExpressionWrapper(
        F("drank_at") - _DRINKING_DAY_SHIFT,
        output_field=DateTimeField(),
    )
    rows = DrinkLog.objects.filter(
        account_id__in=account_ids,
        drink_type=DrinkLog.DrinkType.BEER,
        is_suspect=False,
    )
    if since is not None:
        rows = rows.filter(drank_at__gte=since)
    return (
        rows.annotate(drinking_day=TruncDate(shifted, tzinfo=PRAGUE_TZ))
        .values("account_id", "drinking_day", "cache_key")
        .annotate(beers=Count("id"), spend=Sum("price_czk"), priced=Count("price_czk"))
        .order_by()
    )


def _duel_side(rows: list[dict], account_id: int, *, with_spend: bool) -> dict:
    """Fold one account's evening rows into the Souboj disciplines."""

    mine = [row for row in rows if row["account_id"] == account_id]
    beers = sum(int(row["beers"]) for row in mine)
    evenings = len(mine)
    pubs = len({row["cache_key"] for row in mine if row["cache_key"]})
    body = {
        "beers": beers,
        "evenings": evenings,
        "pubs": pubs,
        # One decimal: the difference between 4.7 and 5.8 beers a night is the
        # whole point of the row, and rounding to whole numbers hides it.
        "beers_per_evening": round(beers / evenings, 1) if evenings else 0.0,
    }
    if with_spend:
        body["spend_czk"] = sum(int(row["spend"] or 0) for row in mine)
        # Price is optional in the app, so say how much of the total is actually
        # backed by a filled-in price instead of showing a confident wrong sum.
        body["priced_beers"] = sum(int(row["priced"]) for row in mine)
    return body


def _duel_month_rows(account_ids: list[int], first_month: date):
    """Beers per (account, month) over the trailing months the chart draws.

    Its own query on purpose. Folding the chart out of the window-filtered rows
    drew four flat months whenever the window was 30 days — months where the
    data had been cut away, not months where nobody drank. The chart is a
    constant six-month backdrop; the window only governs the disciplines.
    """

    shifted = ExpressionWrapper(
        F("drank_at") - _DRINKING_DAY_SHIFT,
        output_field=DateTimeField(),
    )
    since = datetime.combine(first_month, time(hour=4), tzinfo=PRAGUE_TZ)
    return (
        DrinkLog.objects.filter(
            account_id__in=account_ids,
            drink_type=DrinkLog.DrinkType.BEER,
            is_suspect=False,
            drank_at__gte=since,
        )
        .annotate(month=TruncMonth(shifted, tzinfo=PRAGUE_TZ))
        .values("account_id", "month")
        .annotate(beers=Count("id"))
        .order_by()
    )


def _duel_series(rows, me_id: int, friend_id: int, today: date) -> list[dict]:
    """Trailing months of beers for both sides, oldest first."""

    months = _duel_month_starts(today, DUEL_SERIES_MONTHS)
    buckets = {month: {"me": 0, "friend": 0} for month in months}
    for row in rows:
        bucket_at = row["month"]
        if bucket_at is None:
            continue
        # TruncMonth hands back a datetime on some backends and a date on
        # others; the bucket key is the first of the month either way.
        month = date(bucket_at.year, bucket_at.month, 1)
        if month not in buckets:
            continue
        side = "me" if row["account_id"] == me_id else "friend" if row["account_id"] == friend_id else None
        if side is not None:
            buckets[month][side] += int(row["beers"])
    return [
        {"month": month.isoformat(), "me": buckets[month]["me"], "friend": buckets[month]["friend"]}
        for month in months
    ]


class FriendDuelView(APIView):
    """
    GET /v1/friends/<account_id>/duel?window=30d|180d|all

    The Souboj: my numbers against one accepted friend's, discipline by
    discipline. Deliberately NOT a board: it compares two people and names no
    overall winner. The ranking of the whole party is PartyLeaderboardView.

    Only accepted friends, and only when the friend shares their drink feed:
    counters built from ``DrinkLog`` are the private diary, and being findable
    is not consent to expose it. Spend needs its own opt-in from BOTH sides.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def get(self, request: Request, account_id) -> Response:
        window = (request.query_params.get("window") or "180d").strip()
        if window not in DUEL_WINDOWS:
            window = "180d"

        friend = Account.objects.filter(public_id=account_id, status=Account.Status.ACTIVE).first()
        blocked_ids = _blocked_account_ids(request.user)
        is_friend = bool(
            friend is not None
            and friend.id not in blocked_ids
            and Friendship.objects.filter(
                status=Friendship.Status.ACCEPTED,
            )
            .filter(
                Q(requester=request.user, recipient=friend)
                | Q(requester=friend, recipient=request.user)
            )
            .exists()
        )
        if friend is None or not is_friend:
            return Response(
                {"detail": gettext("Tenhle kámoš tu není."), "code": "friend_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        context = _friend_profile_context(request)
        profile = FriendProfileSerializer(friend, context=context).data

        # Ghost mode overrules the feed toggle, exactly like presence does.
        if friend.ghost_mode or not friend.share_drinks_with_parta:
            return Response(
                {
                    "friend": profile,
                    "window": window,
                    "available": False,
                    "unavailable_reason": "not_sharing",
                    "spend_available": False,
                    "me": None,
                    "them": None,
                    "series": [],
                },
                status=status.HTTP_200_OK,
            )

        with_spend = bool(request.user.share_spend_with_parta and friend.share_spend_with_parta)
        now = dj_timezone.now()
        delta = DUEL_WINDOWS[window]
        since = now - delta if delta is not None else None
        if window == "month":
            from .parta_views import duel_month_start

            since = duel_month_start(now)
        account_ids = [request.user.id, friend.id]
        rows = list(_duel_evening_rows(account_ids, since))
        today = dj_timezone.localtime(now, PRAGUE_TZ).date()
        month_rows = _duel_month_rows(
            account_ids, _duel_month_starts(today, DUEL_SERIES_MONTHS)[0]
        )

        return Response(
            {
                "friend": profile,
                "window": window,
                "available": True,
                "unavailable_reason": None,
                "spend_available": with_spend,
                "spend_blocked_by_me": bool(
                    friend.share_spend_with_parta and not request.user.share_spend_with_parta
                ),
                "me": _duel_side(rows, request.user.id, with_spend=with_spend),
                "them": _duel_side(rows, friend.id, with_spend=with_spend),
                "series": _duel_series(month_rows, request.user.id, friend.id, today),
            },
            status=status.HTTP_200_OK,
        )


class FriendActivityView(APIView):
    """POST /v1/friends/pub-activity — share "I'm at this pub" to accepted friends."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def post(self, request: Request) -> Response:
        serializer = FriendActivityRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        now = dj_timezone.now()

        # A future scheduled_for makes this a `plan` (converted to live at that
        # time by the worker); absent or in the past keeps the exact live-now
        # behavior old clients rely on.
        scheduled_for = data.get("scheduled_for")
        is_plan = scheduled_for is not None and scheduled_for > now
        if is_plan:
            max_ahead = timedelta(hours=settings.FRIEND_PLAN_MAX_AHEAD_HOURS)
            if scheduled_for > now + max_ahead:
                return Response(
                    {
                        "detail": gettext("Plán je moc daleko. Zkus dřívější čas."),
                        "code": "invalid_schedule",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            kind = FriendPubActivity.Kind.PLAN
            started_at = scheduled_for
            expires_at = min(
                scheduled_for + FRIEND_ACTIVITY_DEFAULT_TTL,
                scheduled_for + FRIEND_ACTIVITY_MAX_TTL,
            )
        else:
            kind = FriendPubActivity.Kind.LIVE
            started_at = data.get("started_at") or scheduled_for or now
            scheduled_for = None
            requested_expiry = data.get("expires_at")
            max_expiry = started_at + FRIEND_ACTIVITY_MAX_TTL
            expires_at = requested_expiry or started_at + FRIEND_ACTIVITY_DEFAULT_TTL
            if expires_at <= now:
                return Response(
                    {"detail": "expires_at must be in the future.", "code": "expired_activity"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if expires_at > max_expiry:
                expires_at = max_expiry

        identity = _resolve_pub_input(data)
        cache_key = identity.cache_key
        requested_recipient_ids = data.get("recipient_ids")
        blocked_ids = _blocked_account_ids(request.user)
        friend_ids = _accepted_friend_ids(request.user)
        target_friend_ids = _requested_activity_recipient_ids(
            requested_recipient_ids,
            friend_ids=friend_ids,
            blocked_ids=blocked_ids,
        )
        if requested_recipient_ids is not None and not target_friend_ids:
            return Response(
                {"detail": gettext("Vyber aspoň jednoho kámoše z party."), "code": "no_recipients"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        should_notify = False
        try:
            with transaction.atomic():
                # Serialize with visit closure, including a broadcast that was
                # already in flight when the user tapped Dopito.
                Account.objects.select_for_update().get(pk=request.user.pk)
                if not is_plan and PubVisit.objects.filter(
                    account=request.user,
                    cache_key=cache_key,
                    closed_at__isnull=False,
                ).filter(Q(closed_at__gte=started_at) | Q(client_id=data["client_id"])).exists():
                    return Response({"ended": True, "applied": False}, status=status.HTTP_200_OK)
                existing = (
                    FriendPubActivity.objects.select_for_update()
                    .filter(account=request.user, client_id=data["client_id"])
                    .first()
                )
                # The single-active-row invariant is per-kind, so creating a plan
                # never kills my live broadcast (and vice-versa). New-look plans
                # (several per account) and home evenings are never reused or ended here.
                legacy_rows = (
                    Q(place_kind="")
                    if kind == FriendPubActivity.Kind.PLAN
                    else ~Q(place_kind__in=["home", "custom"])
                )
                current_active = (
                    FriendPubActivity.objects.select_for_update()
                    .filter(
                        account=request.user,
                        active=True,
                        expires_at__gt=now,
                        kind=kind,
                    )
                    .filter(legacy_rows)
                    .order_by("-started_at")
                    .first()
                )
                existing_is_live = (
                    existing is not None and existing.active and existing.expires_at > now
                )
                activity = existing if existing_is_live else current_active or existing
                previous_target_ids = (
                    list(
                        FriendPubActivityRecipient.objects.filter(activity=activity).values_list(
                            "account_id", flat=True
                        )
                    )
                    if activity is not None
                    else []
                )
                previous_target_signature = (
                    tuple(sorted(previous_target_ids)) if previous_target_ids else None
                )
                target_signature = (
                    tuple(sorted(target_friend_ids))
                    if requested_recipient_ids is not None
                    else None
                )
                joins_live_ping = (
                    data.get("add_recipients")
                    and not is_plan
                    and requested_recipient_ids is not None
                    and activity is not None
                    and activity.kind == FriendPubActivity.Kind.LIVE
                    and activity.active
                    and activity.expires_at > now
                    and activity.cache_key == cache_key
                )
                if joins_live_ping:
                    # A ping to the whole party already reached everyone, so it stays as it is.
                    notify_ids = (
                        [fid for fid in target_friend_ids if fid not in previous_target_ids]
                        if previous_target_ids
                        else []
                    )
                    should_notify = bool(notify_ids)
                    FriendPubActivityRecipient.objects.bulk_create(
                        [
                            FriendPubActivityRecipient(activity=activity, account_id=friend_id)
                            for friend_id in notify_ids
                        ],
                        ignore_conflicts=True,
                    )
                else:
                    notify_ids = target_friend_ids
                    should_notify = (
                        activity is None
                        or not activity.active
                        or activity.expires_at <= now
                        or activity.cache_key != cache_key
                        or previous_target_signature != target_signature
                        # Every new tour ping tells friends (the app offers one per stop), even at a pub they heard
                        # about from the counter or an earlier walk; a retry of the same ping stays quiet.
                        or (bool(data.get("tour_title")) and activity.client_id != data["client_id"])
                    )
                    if activity is None:
                        activity = FriendPubActivity.objects.create(
                            account=request.user,
                            client_id=data["client_id"],
                            cache_key=cache_key,
                            name=data["name"],
                            lat=data["lat"],
                            lng=data["lng"],
                            city=data.get("city") or "",
                            external_id=data.get("external_id") or "",
                            message=data.get("message") or "",
                            kind=kind,
                            scheduled_for=scheduled_for,
                            started_at=started_at,
                            expires_at=expires_at,
                            active=True,
                        )
                    else:
                        if activity.cache_key != cache_key:
                            # A ping from another pub is a new invitation, so its Domluva starts empty.
                            FriendActivityMessage.objects.filter(activity=activity).delete()
                            FriendActivityChatState.objects.filter(activity=activity).delete()
                        activity.client_id = data["client_id"]
                        activity.cache_key = cache_key
                        activity.name = data["name"]
                        activity.lat = data["lat"]
                        activity.lng = data["lng"]
                        activity.city = data.get("city") or ""
                        activity.external_id = data.get("external_id") or ""
                        activity.message = data.get("message") or ""
                        activity.kind = kind
                        activity.scheduled_for = scheduled_for
                        activity.started_at = started_at
                        activity.expires_at = expires_at
                        activity.active = True
                        activity.save(
                            update_fields=[
                                "client_id",
                                "cache_key",
                                "name",
                                "lat",
                                "lng",
                                "city",
                                "external_id",
                                "message",
                                "kind",
                                "scheduled_for",
                                "started_at",
                                "expires_at",
                                "active",
                                "updated_at",
                            ]
                        )

                    FriendPubActivity.objects.filter(
                        account=request.user,
                        active=True,
                        expires_at__gt=now,
                        kind=kind,
                    ).filter(legacy_rows).exclude(pk=activity.pk).update(active=False, updated_at=now)
                    FriendPubActivityRecipient.objects.filter(activity=activity).delete()
                    if requested_recipient_ids is not None:
                        FriendPubActivityRecipient.objects.bulk_create(
                            [
                                FriendPubActivityRecipient(activity=activity, account_id=friend_id)
                                for friend_id in target_friend_ids
                            ],
                            ignore_conflicts=True,
                        )
        except Exception as exc:  # noqa: BLE001
            logger.error("friends: pub activity failed: %s", exc, exc_info=True)
            return _internal_error()

        # Ghost mode keeps the owner's own activity row (so they can still track
        # their own RSVP roster) but broadcasts NOTHING: no notification rows, no
        # push fanout. The activity also vanishes from friends' active feed via
        # the ghost_mode exclusion in FriendsView.
        is_ghost = bool(getattr(request.user, "ghost_mode", False))
        if should_notify and notify_ids and not is_ghost:
            actor = _friend_display_name(request.user)
            if is_plan:
                local_time = dj_timezone.localtime(scheduled_for, PRAGUE_TZ).strftime("%H:%M")
                title = LocalizedText(gettext_lazy("Kamarád plánuje pivo"))
                body = LocalizedText(
                    gettext_lazy("%(name)s plánuje %(pub)s v %(time)s. Přidáš se?"),
                    {"name": actor, "pub": activity.name, "time": local_time},
                )
                notif_kind = FriendNotification.Kind.FRIEND_PLAN
                push_kind = "friend_plan"
            elif data.get("tour_title"):
                # Same kind as a plain broadcast, so older apps still open Parta on tap.
                title = LocalizedText(gettext_lazy("Kamarád jde tour de pub"))
                body = LocalizedText(
                    gettext_lazy("%(name)s jde tour „%(tour)s“ a teď míří sem: %(pub)s. Přidáš se na jedno?")
                    if data.get("tour_heading")
                    else gettext_lazy("%(name)s jde tour „%(tour)s“ a teď sedí tady: %(pub)s. Přidáš se na jedno?"),
                    {"name": actor, "tour": data["tour_title"], "pub": activity.name},
                )
                notif_kind = FriendNotification.Kind.FRIEND_AT_PUB
                push_kind = "friend_at_pub"
            else:
                title = LocalizedText(gettext_lazy("Kamarád je na pivu"))
                body = LocalizedText(
                    gettext_lazy("%(name)s sedí v %(pub)s. Nechceš se přidat?"),
                    {"name": actor, "pub": activity.name},
                )
                if activity.message:
                    title = LocalizedText(gettext_lazy("%(name)s ti cinká"), {"name": actor})
                    body = f"{activity.message}\n{activity.name}"
                notif_kind = FriendNotification.Kind.FRIEND_AT_PUB
                push_kind = "friend_at_pub"
            _bulk_create_friend_notifications(
                recipient_ids=notify_ids,
                actor=request.user,
                kind=notif_kind,
                title=title,
                body=body,
                activity=activity,
                pub_cache_key=activity.cache_key,
                pub_name=activity.name[:200],
            )
            _dispatch_friend_push(
                notify_ids,
                title,
                body,
                {
                    "kind": push_kind,
                    "activity_id": str(activity.public_id),
                    "pub_cache_key": activity.cache_key,
                },
                category=INVITATION_PUSH_CATEGORY,
            )

        fresh = (
            FriendPubActivity.objects.select_related("account")
            .prefetch_related(*_friend_activity_prefetches())
            .get(pk=activity.pk)
        )
        payload = dict(FriendPubActivitySerializer(fresh, context=_friend_activity_context(request)).data)
        # Additive: how many friends this request told, so "they already know" can be said.
        payload["notified_count"] = len(notify_ids) if should_notify and not is_ghost else 0
        return Response(
            payload,
            status=status.HTTP_201_CREATED if should_notify else status.HTTP_200_OK,
        )

    def delete(self, request: Request, activity_id) -> Response:
        updated = FriendPubActivity.objects.filter(
            account=request.user,
            public_id=activity_id,
            active=True,
        ).update(active=False, updated_at=dj_timezone.now())
        return Response({"ended": updated > 0}, status=status.HTTP_200_OK)


class FriendActivityRespondView(APIView):
    """POST/DELETE /v1/friends/pub-activity/<activity_id>/respond.

    The svolávací smyčka: an accepted friend RSVPs Going / Maybe / Can't to an
    owner's active broadcast. POST upserts my response; DELETE clears it. On a new
    or changed-to-Going response the OWNER gets a FRIEND_RSVP notification + push
    (regardless of broadcast gating — this is a direct reply to them).
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def _load_active_activity(self, activity_id) -> FriendPubActivity | None:
        now = dj_timezone.now()
        return (
            FriendPubActivity.objects.select_related("account")
            .filter(
                public_id=activity_id,
                active=True,
                expires_at__gt=now,
                account__status=Account.Status.ACTIVE,
                account__ghost_mode=False,
            )
            .first()
        )

    def post(self, request: Request, activity_id) -> Response:
        serializer = FriendActivityResponseSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        response_value = serializer.validated_data["response"]
        message_body = serializer.validated_data["message"]

        activity = self._load_active_activity(activity_id)
        if activity is None:
            return Response(
                {"detail": gettext("Tahle hláška už vyšuměla."), "code": "activity_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if activity.account_id == request.user.pk:
            return Response(
                {"detail": gettext("Na vlastní cinknutí reagovat nemusíš."), "code": "self_rsvp"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if activity.account_id in _blocked_account_ids(request.user):
            return Response(
                {"detail": gettext("Tady se reagovat nedá."), "code": "blocked"},
                status=status.HTTP_403_FORBIDDEN,
            )
        if activity.account_id not in _accepted_friend_ids(request.user):
            return Response(
                {"detail": gettext("S tímhle člověkem ještě nejste parta."), "code": "not_friends"},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not _friend_activity_visible_to(activity, request.user):
            return Response(
                {"detail": gettext("Tahle hláška už vyšuměla."), "code": "activity_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        from .parta_chat import (
            ANSWER_TITLES,
            add_message,
            chat_push_data,
            ghost_error,
            message_followers,
            push_message,
        )

        if message_body:
            precondition = ugc_consent_precondition(request)
            if precondition is not None:
                return precondition
            if request.user.ghost_mode:
                return ghost_error()

        new_message = False
        try:
            with transaction.atomic():
                # Lock the activity row so concurrent RSVPs serialise around the
                # owner-notification decision. Scope the lock to the activity row
                # only (of="self") so the joined owner Account row is not locked
                # too on Postgres.
                locked = (
                    FriendPubActivity.objects.select_for_update(of=("self",))
                    .filter(
                        pk=activity.pk,
                        active=True,
                        expires_at__gt=dj_timezone.now(),
                        account__status=Account.Status.ACTIVE,
                        account__ghost_mode=False,
                    )
                    .first()
                )
                if locked is None:
                    return Response(
                        {"detail": gettext("Tahle hláška už vyšuměla."), "code": "activity_not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                existing = (
                    FriendActivityResponse.objects.filter(activity=locked, account=request.user)
                    .only("response")
                    .first()
                )
                previous = existing.response if existing is not None else None
                FriendActivityResponse.objects.update_or_create(
                    activity=locked,
                    account=request.user,
                    defaults={"response": response_value},
                )
                if message_body:
                    _, new_message = add_message(
                        activity,
                        request.user,
                        serializer.validated_data["message_client_id"],
                        message_body,
                    )
        except Exception as exc:  # noqa: BLE001
            logger.error("friends: rsvp failed: %s", exc, exc_info=True)
            return _internal_error()

        is_going = response_value == FriendActivityResponse.Response.GOING
        newly_going = is_going and previous != FriendActivityResponse.Response.GOING
        if newly_going:
            actor_name = _friend_display_name(request.user)
            if isinstance(actor_name, str):
                actor_name = actor_name[:90]
            title = LocalizedText(ANSWER_TITLES["going"], {"name": actor_name})
            body = message_body if new_message else activity.name[:240]
            _create_friend_notification(
                recipient=activity.account,
                actor=request.user,
                kind=FriendNotification.Kind.FRIEND_RSVP,
                title=title,
                body=body,
                activity=activity,
                pub_cache_key=activity.cache_key,
                pub_name=activity.name[:200],
            )
            _dispatch_friend_push(
                [activity.account_id],
                title,
                body,
                {
                    "kind": "friend_rsvp",
                    "activity_id": str(activity.public_id),
                    "pub_cache_key": activity.cache_key,
                    **({"chat": True} if new_message else {}),
                },
            )
        if new_message:
            followers = message_followers(activity, request.user)
            host_heard = newly_going
            if not host_heard and response_value != previous and activity.account_id in followers:
                _dispatch_friend_push(
                    [activity.account_id],
                    LocalizedText(ANSWER_TITLES[response_value], {"name": _friend_display_name(request.user)}),
                    message_body,
                    chat_push_data(activity),
                )
                host_heard = True
            push_message(
                activity,
                request.user,
                message_body,
                [fid for fid in followers if not (host_heard and fid == activity.account_id)],
            )

        fresh = (
            FriendPubActivity.objects.select_related("account")
            .prefetch_related(*_friend_activity_prefetches())
            .get(pk=activity.pk)
        )
        return Response(
            FriendPubActivitySerializer(fresh, context=_friend_activity_context(request)).data,
            status=status.HTTP_200_OK,
        )

    def delete(self, request: Request, activity_id) -> Response:
        # Idempotent: a missing row is still a success so an offline retry queue
        # can replay safely. We do NOT require the activity to be active so a
        # responder can always retract.
        activity = FriendPubActivity.objects.filter(public_id=activity_id).first()
        if activity is None:
            return Response({"removed": False}, status=status.HTTP_200_OK)
        deleted, _ = FriendActivityResponse.objects.filter(
            activity=activity, account=request.user
        ).delete()
        return Response({"removed": deleted > 0}, status=status.HTTP_200_OK)


class FriendActivityReactView(APIView):
    """POST/DELETE /v1/friends/pub-activity/<activity_id>/react — the "Na zdraví" loop.

    A lightweight acknowledgement from the quiet majority. Unlike an RSVP, a
    reaction is allowed against a PAST / expired activity (cheering the memory from
    the feed). POST upserts my reaction; DELETE retracts it. A newly-created
    reaction notifies the owner (``friend_cheers`` in-app + push), deduped within
    ``FRIEND_REACTION_NOTIFY_COOLDOWN_MIN`` so undo/redo does not spam.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def _load_activity(self, activity_id) -> FriendPubActivity | None:
        return (
            FriendPubActivity.objects.select_related("account")
            .filter(public_id=activity_id)
            .first()
        )

    def _serialize_fresh(self, request, activity) -> dict:
        fresh = (
            FriendPubActivity.objects.select_related("account")
            .prefetch_related(*_friend_activity_prefetches())
            .get(pk=activity.pk)
        )
        return FriendPubActivitySerializer(fresh, context=_friend_activity_context(request)).data

    def post(self, request: Request, activity_id) -> Response:
        serializer = FriendActivityReactionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"detail": gettext("Tuhle reakci neznám."), "code": "invalid_reaction"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reaction_value = serializer.validated_data["reaction"]

        activity = self._load_activity(activity_id)
        if activity is None:
            return Response(
                {"detail": gettext("Tahle hláška už vyšuměla."), "code": "activity_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if activity.account_id == request.user.pk:
            return Response(
                {"detail": gettext("Na vlastní cinknutí si připít nemusíš."), "code": "self_reaction"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if activity.account_id in _blocked_account_ids(request.user):
            return Response(
                {"detail": gettext("Tady se reagovat nedá."), "code": "blocked"},
                status=status.HTTP_403_FORBIDDEN,
            )
        if activity.account_id not in _accepted_friend_ids(request.user):
            return Response(
                {"detail": gettext("S tímhle člověkem ještě nejste parta."), "code": "not_friends"},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not _friend_activity_visible_to(activity, request.user):
            return Response(
                {"detail": gettext("Tahle hláška už vyšuměla."), "code": "activity_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        now = dj_timezone.now()
        try:
            with transaction.atomic():
                _, created = FriendActivityReaction.objects.update_or_create(
                    activity=activity,
                    account=request.user,
                    defaults={"kind": reaction_value},
                )
        except Exception as exc:  # noqa: BLE001
            logger.error("friends: reaction failed: %s", exc, exc_info=True)
            return _internal_error()

        if created:
            # Dedup: only notify if no friend_cheers for (me, activity) landed in
            # the owner's inbox within the cooldown window.
            cooldown = now - timedelta(minutes=settings.FRIEND_REACTION_NOTIFY_COOLDOWN_MIN)
            already_notified = FriendNotification.objects.filter(
                recipient=activity.account,
                actor=request.user,
                activity=activity,
                kind=FriendNotification.Kind.FRIEND_CHEERS,
                created_at__gte=cooldown,
            ).exists()
            if not already_notified:
                title = LocalizedText(gettext_lazy("Na zdraví!"))
                body = LocalizedText(
                    gettext_lazy("%(name)s ti připil. Na zdraví!"),
                    {"name": _friend_display_name(request.user)},
                )
                _create_friend_notification(
                    recipient=activity.account,
                    actor=request.user,
                    kind=FriendNotification.Kind.FRIEND_CHEERS,
                    title=title,
                    body=body,
                    activity=activity,
                    pub_cache_key=activity.cache_key,
                    pub_name=activity.name[:200],
                )
                _dispatch_friend_push(
                    [activity.account_id],
                    title,
                    body,
                    {
                        "kind": "friend_cheers",
                        "activity_id": str(activity.public_id),
                    },
                )

        return Response(self._serialize_fresh(request, activity), status=status.HTTP_200_OK)

    def delete(self, request: Request, activity_id) -> Response:
        # Idempotent retract: a missing reaction is still a success so an offline
        # replay is safe. A gone activity returns {"removed": bool}.
        activity = self._load_activity(activity_id)
        if activity is None:
            return Response({"removed": False}, status=status.HTTP_200_OK)
        FriendActivityReaction.objects.filter(activity=activity, account=request.user).delete()
        return Response(self._serialize_fresh(request, activity), status=status.HTTP_200_OK)


class BeerCheckInView(APIView):
    """GET/POST/DELETE beer diary check-ins.

    ``GET ?rated=1`` lists my newest rated check-in of every beer; ``&view=stars``
    sends only its name, brewery, product, stars and time.

    POST is idempotent on (account, client_id) so mobile offline retries can
    safely replay. The payload never accepts raw GPS, only a chosen pub identity.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def get(self, request: Request) -> Response:
        if request.query_params.get("rated") == "1":
            if request.query_params.get("view") == "stars":
                stars = self._latest_per_name(
                    self._rated(request.user).values(
                        "beer_name", "brewery_name", "rating", "updated_at", beer_product_key=F("beer_product__key")
                    )
                )
                return Response({"checkins": RatedBeerSerializer(stars, many=True).data}, status=status.HTTP_200_OK)
            rows = self._latest_rating_per_name(request.user)
        else:
            rows = (
                _beer_checkin_queryset()
                .filter(account=request.user)
                .order_by("-checked_in_at", "created_at", "id")[:100]
            )
        return Response(
            {
                "checkins": BeerCheckInSerializer(
                    rows, many=True, context=_beer_checkin_context(request)
                ).data
            },
            status=status.HTTP_200_OK,
        )

    @staticmethod
    def _rated(account: Account):
        return account.beer_checkins.filter(rating__isnull=False).order_by(
            "-checked_in_at", "created_at", "id"
        )

    @staticmethod
    def _latest_per_name(rows) -> list[dict]:
        latest: dict[str, dict] = {}
        for row in rows:
            latest.setdefault(" ".join(row["beer_name"].lower().split()), row)
        return list(latest.values())[:1000]

    @classmethod
    def _latest_rating_per_name(cls, account: Account) -> list[BeerCheckIn]:
        ids = [row["id"] for row in cls._latest_per_name(cls._rated(account).values("id", "beer_name"))]
        rows = _beer_checkin_queryset().in_bulk(ids)
        return [rows[checkin_id] for checkin_id in ids]

    def post(self, request: Request) -> Response:
        serializer = BeerCheckInRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        if (data.get("visibility") or BeerCheckIn.Visibility.PRIVATE) in (
            BeerCheckIn.Visibility.FRIENDS,
            BeerCheckIn.Visibility.PUBLIC,
        ):
            precondition = ugc_consent_precondition(request)
            if precondition is not None:
                return precondition

        match_cache = BeerCatalogMatchCache()
        catalog_match = match_beer_identity(
            data["beer_name"],
            data.get("brewery_name") or "",
            match_cache=match_cache,
        )
        product = catalog_match.product if catalog_match is not None else None
        brand = catalog_match.brand if product is not None else None
        pub_identity = resolve_pub_identity(
            data.get("pub_cache_key") or "",
            data.get("pub_name") or "",
            city=data.get("pub_city") or "",
        )
        defaults = {
            "beer_name": data["beer_name"],
            "brewery_name": data.get("brewery_name") or "",
            "beer_product": product,
            "beer_style": data.get("beer_style") or "",
            "abv": data.get("abv"),
            "quantity": data.get("quantity") or 1,
            "price_czk": data.get("price_czk"),
            "rating": data.get("rating"),
            "tags": data.get("tags") or [],
            "note": data.get("note") or "",
            "pub_cache_key": pub_identity.cache_key,
            "pub_name": data.get("pub_name") or "",
            "pub_city": data.get("pub_city") or "",
            "visit_client_id": data.get("visit_client_id"),
            "visibility": data.get("visibility") or BeerCheckIn.Visibility.PRIVATE,
            "beer_key": product.key
            if product is not None
            else _beer_identity_key(data["beer_name"]),
            "brewery_key": (
                brand.key
                if brand is not None and (data.get("brewery_name") or "").strip()
                else _beer_identity_key(data.get("brewery_name") or "")
            ),
            "checked_in_at": data.get("checked_in_at") or dj_timezone.now(),
            "ended_at": data.get("ended_at"),
        }

        try:
            with transaction.atomic():
                account = Account.objects.select_for_update().get(pk=request.user.pk)
                existed = BeerCheckIn.objects.filter(
                    account=account,
                    client_id=data["client_id"],
                ).exists()
                if not existed:
                    _award_first_diary_event_xp(
                        account=account,
                        event_model=BeerCheckIn,
                        timestamp_field="checked_in_at",
                        occurred_at=defaults["checked_in_at"],
                        amount=settings.PIVAR_XP_CHECKIN,
                    )
                checkin, created = BeerCheckIn.objects.update_or_create(
                    account=account,
                    client_id=data["client_id"],
                    defaults=defaults,
                )
        except Exception as exc:  # noqa: BLE001
            logger.error("beer_checkins: upsert failed: %s", exc, exc_info=True)
            return _internal_error()

        fresh = _beer_checkin_queryset().get(pk=checkin.pk)
        return Response(
            BeerCheckInSerializer(fresh, context=_beer_checkin_context(request)).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request: Request, client_id) -> Response:
        return _idempotent_delete(
            BeerCheckIn.objects.filter(account=request.user, client_id=client_id),
            scope="beer_checkins",
            key_label="client_id",
        )


class BeerCheckInFeedView(APIView):
    """GET /v1/beer-checkins/feed — friends-only beer check-in feed."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        blocked_ids = _blocked_account_ids(request.user)
        friend_ids = [fid for fid in _accepted_friend_ids(request.user) if fid not in blocked_ids]
        rows = (
            _beer_checkin_queryset()
            .filter(
                account_id__in=friend_ids,
                account__status=Account.Status.ACTIVE,
                account__ghost_mode=False,
                visibility__in=BEER_CHECKIN_SHARED_VISIBILITIES,
            )
            .order_by("-checked_in_at", "created_at", "id")[:200]
        )
        return Response(
            {
                "checkins": BeerCheckInSerializer(
                    rows, many=True, context=_beer_checkin_context(request)
                ).data
            },
            status=status.HTTP_200_OK,
        )


class BeerCheckInReactView(APIView):
    """POST/DELETE /v1/beer-checkins/<id>/react — "Na zdraví" on a beer check-in."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def _load_visible_checkin(self, request: Request, checkin_id) -> BeerCheckIn | None:
        return (
            BeerCheckIn.objects.select_related("account")
            .filter(
                public_id=checkin_id,
                visibility__in=BEER_CHECKIN_SHARED_VISIBILITIES,
                account__status=Account.Status.ACTIVE,
                account__ghost_mode=False,
            )
            .first()
        )

    def _can_react(self, request: Request, checkin: BeerCheckIn) -> Response | None:
        if checkin.account_id == request.user.pk:
            return Response(
                {"detail": gettext("Na vlastní pivo si připít nemusíš."), "code": "self_reaction"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if checkin.account_id in _blocked_account_ids(request.user):
            return Response(
                {"detail": gettext("Tady se reagovat nedá."), "code": "blocked"},
                status=status.HTTP_403_FORBIDDEN,
            )
        # A public review takes a round from anyone; a party check-in only from friends.
        if checkin.visibility != BeerCheckIn.Visibility.PUBLIC and checkin.account_id not in _accepted_friend_ids(
            request.user
        ):
            return Response(
                {"detail": gettext("S tímhle člověkem ještě nejste parta."), "code": "not_friends"},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def _serialize_fresh(self, request: Request, checkin: BeerCheckIn) -> dict:
        fresh = _beer_checkin_queryset().get(pk=checkin.pk)
        return BeerCheckInSerializer(fresh, context=_beer_checkin_context(request)).data

    def post(self, request: Request, checkin_id) -> Response:
        serializer = BeerCheckInReactionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"detail": gettext("Tuhle reakci neznám."), "code": "invalid_reaction"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        checkin = self._load_visible_checkin(request, checkin_id)
        if checkin is None:
            return Response(
                {"detail": gettext("Tenhle zápis nevidím."), "code": "checkin_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        error = self._can_react(request, checkin)
        if error is not None:
            return error
        try:
            BeerCheckInReaction.objects.update_or_create(
                checkin=checkin,
                account=request.user,
                defaults={"kind": serializer.validated_data["reaction"]},
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("beer_checkins: reaction failed: %s", exc, exc_info=True)
            return _internal_error()
        data = self._serialize_fresh(request, checkin)
        if checkin.account_id not in _accepted_friend_ids(request.user):
            # A stranger reacting to a public review learns only the reaction state,
            # not the times, pub and price the full check-in carries.
            data = {key: data[key] for key in ("id", "reactions", "my_reaction")}
        return Response(data, status=status.HTTP_200_OK)

    def delete(self, request: Request, checkin_id) -> Response:
        checkin = BeerCheckIn.objects.filter(public_id=checkin_id).first()
        if checkin is None:
            return Response({"removed": False}, status=status.HTTP_200_OK)
        deleted, _ = BeerCheckInReaction.objects.filter(
            checkin=checkin, account=request.user
        ).delete()
        return Response({"removed": deleted > 0}, status=status.HTTP_200_OK)


def _encode_nights_cursor(night: PublishedNight) -> str:
    payload = json.dumps(
        {"created_at": night.created_at.isoformat(), "id": night.pk},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_nights_cursor(value: str) -> tuple[datetime, int]:
    try:
        padded = value + "=" * (-len(value) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
        created_at = datetime.fromisoformat(payload["created_at"])
        row_id = payload["id"]
        if dj_timezone.is_naive(created_at) or type(row_id) is not int or row_id < 1:
            raise ValueError
    except (
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
        UnicodeError,
        binascii.Error,
    ) as exc:
        raise ValueError("Invalid nights cursor.") from exc
    return created_at, row_id


def _sync_published_night_pub_references(night: PublishedNight) -> None:
    """Keep the normalized, non-location index aligned with explicit pub names."""

    wanted = {
        name_key for name in night.pub_names or [] if (name_key := normalize_pub_name(str(name)))
    }
    existing = set(night.pub_references.values_list("name_key", flat=True))
    stale = existing - wanted
    if stale:
        night.pub_references.filter(name_key__in=stale).delete()
    PublishedNightPubReference.objects.bulk_create(
        [
            PublishedNightPubReference(night=night, name_key=name_key)
            for name_key in sorted(wanted - existing)
        ],
        ignore_conflicts=True,
    )


class PublishedNightView(APIView):
    """POST/DELETE /v1/nights — publish or unpublish one finished night."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def post(self, request: Request) -> Response:
        serializer = PublishedNightRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition

        data = serializer.validated_data
        data["updated_at"] = bounded_client_time(data["updated_at"])
        defaults = {
            "drinking_day": data["drinking_day"],
            "started_at": data["started_at"],
            "ended_at": data["ended_at"],
            "beer_count": data["beer_count"],
            "wine_count": data["wine_count"],
            "soft_drink_count": data["soft_drink_count"],
            "shot_count": data["shot_count"],
            "pub_names": data["pub_names"],
            "city": data.get("city") or "",
            "duration_minutes": data.get("duration_minutes"),
            "visibility": data["visibility"],
            "updated_at": data["updated_at"],
        }
        try:
            with transaction.atomic():
                # Lock the account because an absent row cannot be locked. This
                # serialises the two legitimate publishers for one drinking day
                # (recap and Výčep) without relying on a uniqueness exception.
                account = (
                    Account.objects.select_for_update()
                    .filter(pk=request.user.pk, status=Account.Status.ACTIVE)
                    .first()
                )
                if account is None:
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                # Resolve optional party references only after the Account lock.
                # A concurrent merge then either waits and rewrites this new row,
                # or finishes first and exposes its stable code/game aliases.
                story_updates = _published_night_story_updates(data, account)
                locked = list(
                    PublishedNight.objects.select_for_update().filter(account=account)
                )
                by_day = next(
                    (night for night in locked if night.drinking_day == data["drinking_day"]),
                    None,
                )
                by_client = next(
                    (
                        night
                        for night in locked
                        if data["client_id"] == night.client_id
                        or data["client_id"] in (night.client_aliases or [])
                    ),
                    None,
                )
                if by_day is not None and by_client is not None and by_day.pk != by_client.pk:
                    return Response(
                        {
                            "code": "night_identity_conflict",
                            "detail": gettext("Tento večer se nepodařilo bezpečně spárovat."),
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                existing = by_day or by_client
                if existing is not None and data["client_id"] not in (
                    existing.client_aliases or []
                ):
                    existing.client_aliases = [
                        *list(existing.client_aliases or []),
                        data["client_id"],
                    ]
                    existing.save(update_fields=["client_aliases"])
                if existing is not None and existing.updated_at > data["updated_at"]:
                    night = existing
                    created = False
                elif existing is not None:
                    for field, value in {**defaults, **story_updates}.items():
                        setattr(existing, field, value)
                    existing.save(update_fields=[*defaults.keys(), *story_updates.keys()])
                    night = existing
                    created = False
                else:
                    night = PublishedNight.objects.create(
                        account=account,
                        client_id=data["client_id"],
                        client_aliases=[data["client_id"]],
                        **defaults,
                        **story_updates,
                    )
                    created = True
                _sync_published_night_pub_references(night)
        except Exception as exc:  # noqa: BLE001
            logger.error("nights: upsert failed: %s", exc, exc_info=True)
            return _internal_error()

        fresh = _published_night_queryset(account).get(pk=night.pk)
        return Response(
            {
                "night": PublishedNightSerializer(
                    fresh,
                    context=_published_night_context(request),
                ).data
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request: Request, client_id) -> Response:
        night = next(
            (
                row
                for row in PublishedNight.objects.filter(account=request.user)
                if client_id == row.client_id or client_id in (row.client_aliases or [])
            ),
            None,
        )
        return _idempotent_delete(
            (
                PublishedNight.objects.filter(pk=night.pk)
                if night is not None
                else PublishedNight.objects.none()
            ),
            scope="nights",
            key_label="client_id",
        )


class PublishedNightFeedView(APIView):
    """GET /v1/nights/feed — cursor-paginated friends or global Výčep."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        serializer = PublishedNightFeedQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data

        blocked_ids = _blocked_account_ids(request.user)
        rows = _published_night_queryset(request.user).filter(
            account__status=Account.Status.ACTIVE,
            is_removed=False,
        )
        if blocked_ids:
            rows = rows.exclude(account_id__in=blocked_ids)

        # Public-profile activity has an explicit contract instead of relying on
        # the caller to choose the right scope. Even an accepted friend cannot
        # widen this branch to FRIENDS posts by sending scope=friends.
        if data.get("public_author") is not None:
            rows = rows.filter(
                account__public_id=data["public_author"],
                visibility=PublishedNight.Visibility.PUBLIC,
            ).exclude(Q(account__nickname__isnull=True) | Q(account__nickname=""))
        elif data["mine"]:
            rows = rows.filter(account=request.user)
        elif data["scope"] == "friends":
            friend_ids = set(_accepted_friend_ids(request.user))
            friend_ids.difference_update(blocked_ids)
            rows = rows.filter(
                Q(account=request.user)
                | Q(
                    account_id__in=friend_ids,
                    account__ghost_mode=False,
                    visibility__in=(
                        PublishedNight.Visibility.FRIENDS,
                        PublishedNight.Visibility.PUBLIC,
                    ),
                )
            )
        else:
            rows = rows.filter(visibility=PublishedNight.Visibility.PUBLIC).exclude(
                Q(account__nickname__isnull=True) | Q(account__nickname="")
            )

        if data.get("author") is not None:
            rows = rows.filter(account__public_id=data["author"])
        if data.get("pub"):
            rows = rows.filter(pub_references__name_key=normalize_pub_name(data["pub"]))

        cursor = data.get("cursor") or ""
        if cursor:
            try:
                cursor_created_at, cursor_id = _decode_nights_cursor(cursor)
            except ValueError:
                return Response(
                    {"cursor": ["Invalid cursor."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            rows = rows.filter(
                Q(created_at__lt=cursor_created_at)
                | Q(created_at=cursor_created_at, id__lt=cursor_id)
            )

        limit = data["limit"]
        fetched = list(rows.order_by("-created_at", "-id")[: limit + 1])
        page = fetched[:limit]
        next_cursor = _encode_nights_cursor(page[-1]) if len(fetched) > limit else None
        return Response(
            {
                "nights": PublishedNightSerializer(
                    page,
                    many=True,
                    context=_published_night_context(request),
                ).data,
                "next_cursor": next_cursor,
            },
            status=status.HTTP_200_OK,
        )


class PublishedNightDetailView(APIView):
    """GET /v1/nights/<id>/detail — the same safe post, one at a time."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request, night_id) -> Response:
        night = _visible_published_night(request.user, night_id)
        if night is None:
            return Response(
                {"detail": gettext("Tenhle večer nevidím."), "code": "night_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(
            {
                "night": PublishedNightSerializer(
                    night,
                    context=_published_night_context(request),
                ).data
            },
            status=status.HTTP_200_OK,
        )


def _visible_night_comments(night: PublishedNight, viewer: Account):
    blocked_ids = _blocked_account_ids(viewer)
    rows = PublishedNightComment.objects.select_related("account", "night__account").filter(
        night=night,
        is_removed=False,
        account__status=Account.Status.ACTIVE,
    )
    if blocked_ids:
        rows = rows.exclude(account_id__in=blocked_ids)
    return rows.order_by("created_at", "id")


class PublishedNightCommentView(APIView):
    """GET/POST /v1/nights/<id>/comments with post visibility inherited."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "night_comments"

    def get_throttles(self):
        # Reads are bounded to 100 rows and share the normal social-read budget;
        # writes get the deliberately tighter anti-spam bucket.
        self.throttle_scope = (
            "friends_dashboard" if self.request.method == "GET" else "night_comments"
        )
        return super().get_throttles()

    def get(self, request: Request, night_id) -> Response:
        night = _visible_published_night(request.user, night_id)
        if night is None:
            return Response(
                {"detail": gettext("Tenhle večer nevidím."), "code": "night_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        rows = list(_visible_night_comments(night, request.user)[:100])
        return Response(
            {
                "comments": PublishedNightCommentSerializer(
                    rows,
                    many=True,
                    context=_published_night_context(request),
                ).data
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request: Request, night_id) -> Response:
        night = _visible_published_night(request.user, night_id)
        if night is None:
            return Response(
                {"detail": gettext("Tenhle večer nevidím."), "code": "night_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition
        serializer = PublishedNightCommentRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data

        comment, created = PublishedNightComment.objects.get_or_create(
            account=request.user,
            client_id=data["client_id"],
            defaults={"night": night, "body": data["body"]},
        )
        if comment.night_id != night.pk:
            return Response(
                {
                    "detail": gettext("Komentář se nepodařilo bezpečně spárovat."),
                    "code": "comment_identity_conflict",
                },
                status=status.HTTP_409_CONFLICT,
            )
        if comment.is_removed:
            return Response(
                {
                    "detail": gettext("Tenhle komentář už byl smazaný."),
                    "code": "comment_removed",
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(
            {
                "comment": PublishedNightCommentSerializer(
                    comment,
                    context=_published_night_context(request),
                ).data
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class PublishedNightCommentDeleteView(APIView):
    """DELETE one comment; author or owner of the night may moderate it."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "night_comments"

    def delete(self, request: Request, night_id, comment_id) -> Response:
        comment = (
            PublishedNightComment.objects.select_related("night")
            .filter(public_id=comment_id, night__public_id=night_id)
            .first()
        )
        if comment is None or request.user.pk not in (
            comment.account_id,
            comment.night.account_id,
        ):
            return Response(
                {"detail": gettext("Komentář tu není."), "code": "comment_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if not comment.is_removed:
            comment.is_removed = True
            comment.save(update_fields=["is_removed", "updated_at"])
        return Response({"removed": True}, status=status.HTTP_200_OK)


class PublishedNightReactView(APIView):
    """POST/DELETE /v1/nights/<public_id>/react — buy a symbolic round."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def _validate_target(
        self, request: Request, night_id
    ) -> tuple[PublishedNight | None, Response | None]:
        night = _visible_published_night(request.user, night_id)
        if night is None:
            return None, Response(
                {"detail": gettext("Tenhle večer nevidím."), "code": "night_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if night.account_id == request.user.pk:
            return None, Response(
                {"detail": gettext("Vlastní rundu si kupovat nemusíš."), "code": "self_reaction"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return night, None

    def _response(self, night: PublishedNight, *, my_round: bool) -> Response:
        return Response(
            {"rounds": NightRound.objects.filter(night=night).count(), "my_round": my_round},
            status=status.HTTP_200_OK,
        )

    def post(self, request: Request, night_id) -> Response:
        night, error = self._validate_target(request, night_id)
        if error is not None:
            return error
        try:
            NightRound.objects.update_or_create(night=night, account=request.user)
        except Exception as exc:  # noqa: BLE001
            logger.error("nights: round reaction failed: %s", exc, exc_info=True)
            return _internal_error()
        return self._response(night, my_round=True)

    def delete(self, request: Request, night_id) -> Response:
        night, error = self._validate_target(request, night_id)
        if error is not None:
            return error
        NightRound.objects.filter(night=night, account=request.user).delete()
        return self._response(night, my_round=False)


class BeerMemoryView(APIView):
    """GET /v1/beers/memory — caller-only lightweight beer memory."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        beer_name = (request.query_params.get("beer_name") or "").strip()
        brewery_name = (request.query_params.get("brewery_name") or "").strip()
        rows = []
        if beer_name:
            match_cache = BeerCatalogMatchCache()
            rows = list(
                BeerCheckIn.objects.filter(account=request.user)
                .filter(
                    _beer_identity_query(
                        beer_name,
                        brewery_name,
                        match_cache=match_cache,
                    )
                )
                .only("checked_in_at", "pub_name", "rating", "tags")
                .order_by("checked_in_at", "id")
            )
        tag_counts = _beer_tag_counts(row.tags for row in rows)
        ratings = [row.rating for row in rows if row.rating is not None]
        first = rows[0] if rows else None
        last = rows[-1] if rows else None
        return Response(
            {
                "beer_name": beer_name,
                "brewery_name": brewery_name,
                "my_count": len(rows),
                "first_checked_in_at": first.checked_in_at if first else None,
                "last_checked_in_at": last.checked_in_at if last else None,
                "last_pub_name": last.pub_name if last else "",
                "last_rating": float(last.rating) if last and last.rating is not None else None,
                "my_average_rating": float(sum(ratings) / len(ratings)) if ratings else None,
                "top_tags": _beer_top_tags(tag_counts),
            },
            status=status.HTTP_200_OK,
        )


class BeerDetailView(APIView):
    """GET /v1/beers/detail?beer_name=&brewery_name= — personal + party aggregate."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        beer_name = (request.query_params.get("beer_name") or "").strip()
        brewery_name = (request.query_params.get("brewery_name") or "").strip()
        # Additive (Piva tab): a catalogue key alone is enough; its name stands in for beer_name.
        product = piva_views.resolve_product(
            (request.query_params.get("product") or "").strip(), beer_name, brewery_name
        )
        by_product = not beer_name and product is not None
        if by_product:
            beer_name, brewery_name = product.name, product.brand_name
        if not beer_name:
            return Response(
                {"detail": "beer_name is required.", "code": "missing_beer_name"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        match_cache = BeerCatalogMatchCache()
        # By catalogue key, every check-in matched to the beer counts, whatever brewery was typed.
        identity = (
            Q(beer_product=product)
            if by_product
            else _beer_identity_query(
                beer_name,
                brewery_name,
                exact_brewery=True,
                match_cache=match_cache,
            )
        )
        blocked_ids = _blocked_account_ids(request.user)
        friend_ids = [fid for fid in _accepted_friend_ids(request.user) if fid not in blocked_ids]
        mine = BeerCheckIn.objects.filter(account=request.user).filter(identity)
        party = BeerCheckIn.objects.filter(
            account_id__in=friend_ids,
            account__status=Account.Status.ACTIVE,
            account__ghost_mode=False,
            visibility__in=BEER_CHECKIN_SHARED_VISIBILITIES,
        ).filter(identity)
        party_accounts = Account.objects.filter(id__in=party.values("account_id")).order_by(
            "nickname",
            "display_name",
        )
        recent = (
            _beer_checkin_queryset()
            .filter(
                Q(account=request.user) | Q(account_id__in=friend_ids),
            )
            .filter(identity)
            .filter(Q(account=request.user) | Q(visibility__in=BEER_CHECKIN_SHARED_VISIBILITIES))
            .filter(
                Q(account=request.user)
                | Q(account__status=Account.Status.ACTIVE, account__ghost_mode=False)
            )
            .exclude(account_id__in=blocked_ids)
            .order_by("-checked_in_at", "created_at", "id")[:20]
        )
        my_history = (
            _beer_checkin_queryset()
            .filter(account=request.user)
            .filter(identity)
            .order_by("-checked_in_at", "created_at", "id")[:50]
        )
        my_summary = mine.aggregate(
            count=Count("id"),
            first_checked_in_at=Min("checked_in_at"),
            average_rating=Avg("rating"),
        )
        return Response(
            {
                "beer_name": beer_name,
                "brewery_name": brewery_name,
                "my_count": my_summary["count"],
                "first_checked_in_at": (
                    my_summary["first_checked_in_at"] if my_summary["count"] else None
                ),
                "party_count": party.count(),
                "my_average_rating": my_summary["average_rating"],
                "party_average_rating": party.aggregate(value=Avg("rating"))["value"],
                "my_tags": _beer_tag_counts(mine.values_list("tags", flat=True)),
                "party_drinkers": FriendProfileSerializer(
                    party_accounts,
                    many=True,
                    context=_friend_profile_context(request),
                ).data,
                "recent_checkins": BeerCheckInSerializer(
                    recent,
                    many=True,
                    context=_beer_checkin_context(request),
                ).data,
                "my_history": BeerCheckInSerializer(
                    my_history,
                    many=True,
                    context=_beer_checkin_context(request),
                ).data,
                **piva_views.beer_global_detail(
                    product, *piva_views._location(request), viewer=request.user
                ),
            },
            status=status.HTTP_200_OK,
        )


def _beer_photo_queryset(contest: PhotoContest):
    """Photos annotated with ``in_contest`` against the given (current open) round."""
    return BeerPhoto.objects.annotate(
        in_contest=Exists(PhotoContestEntry.objects.filter(photo=OuterRef("pk"), contest=contest))
    )


def _photo_contest_entry_queryset(contest: PhotoContest):
    """Contest entries with author + photo joined and votes pre-aggregated."""
    return (
        PhotoContestEntry.objects.filter(contest=contest)
        .select_related("account", "photo")
        .annotate(vote_count=Count("votes"))
    )


def _photo_contest_entry_context(request: Request, contest: PhotoContest) -> dict:
    """Serializer context for PhotoContestEntrySerializer (one vote lookup).

    ``my_vote_entry_pk`` is the newest runda, the single vote released clients
    understand; ``my_vote_entry_pks`` holds every entry the caller gave one.
    """
    voted = list(
        PhotoContestVote.objects.filter(contest=contest, voter=request.user)
        .order_by("-created_at", "-pk")
        .values_list("entry_id", flat=True)
    )
    return {
        "request": request,
        "account": request.user,
        "my_vote_entry_pk": voted[0] if voted else None,
        "my_vote_entry_pks": set(voted),
    }


def _photo_contest_my_result(contest: PhotoContest, account: Account) -> dict:
    """The requesting account's durable outcome for one closed round.

    Deleting the entry photo cascades the entry (and votes attached to it), so
    deleted history can only degrade to the documented non-entry defaults. The
    monotonic lifetime win counter remains durable independently.
    """
    entry = (
        PhotoContestEntry.objects.filter(contest=contest, account=account)
        .annotate(vote_count=Count("votes"))
        .order_by(F("final_rank").asc(nulls_last=True), F("final_votes").desc(nulls_last=True), "-vote_count")
        .values("final_rank", "final_votes", "vote_count")
        .first()
    )
    rank = entry["final_rank"] if entry is not None else None
    wins_count = (
        AccountUsageStats.objects.filter(account=account)
        .values_list("photo_contest_wins_count", flat=True)
        .first()
        or 0
    )
    return {
        "entered": entry is not None,
        "voted": PhotoContestVote.objects.filter(contest=contest, voter=account).exists(),
        "rank": rank,
        # Older closed rounds predate final_votes on non-podium entries; their
        # surviving immutable vote rows are the best available final count.
        "votes": (
            int(entry["final_votes"] if entry["final_votes"] is not None else entry["vote_count"])
            if entry is not None
            else 0
        ),
        "xp_awarded": _rank_xp(rank) if rank is not None else 0,
        "wins_count": int(wins_count),
    }


def _photo_not_found() -> Response:
    return Response(
        {"detail": gettext("Tuhle fotku nevidím."), "code": "photo_not_found"},
        status=status.HTTP_404_NOT_FOUND,
    )


class BeerPhotoView(APIView):
    """Beer-photo diary plus durable delete-by-client cancellation.

    GET/POST /v1/beer-photos, DELETE /v1/beer-photos/<id>, and idempotent
    DELETE /v1/beer-photos/by-client/<client_id>.

    POST is ``multipart/form-data`` with an ``image`` file part plus form fields
    (``client_id`` required). Idempotent on (account, client_id): an offline
    retry returns the EXISTING photo with 200 and never re-processes the image.
    Every upload is re-decoded and re-encoded to a downscaled webp (EXIF —
    including any GPS — stripped). A per-account total cap bounds media-volume
    cost. DELETE hides the row immediately and durably queues storage cleanup;
    an entry in the current open contest (and its votes) cascades away with the
    photo.

    ``parser_classes`` is overridden LOCALLY to MultiPartParser — the global
    default stays JSON-only so no other endpoint is affected.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser]
    throttle_classes = [ScopedRateThrottle]

    def get_throttles(self):
        # POST re-encodes an image and writes to the media volume, so it gets
        # the tight per-account daily budget; GET/DELETE reuse the friends write
        # scope like the other diary endpoints.
        self.throttle_scope = "beer_photo_upload" if self.request.method == "POST" else "friends"
        return super().get_throttles()

    def get(self, request: Request) -> Response:
        contest = current_photo_contest()
        rows = (
            _beer_photo_queryset(contest)
            .filter(account=request.user)
            .order_by("-taken_at")[: settings.BEER_PHOTO_MAX_PER_ACCOUNT]
        )
        return Response(
            {"photos": BeerPhotoSerializer(rows, many=True, context={"request": request}).data},
            status=status.HTTP_200_OK,
        )

    def post(self, request: Request) -> Response:
        serializer = BeerPhotoUploadSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data
        if (data.get("visibility") or BeerPhoto.Visibility.FRIENDS) in (
            BeerPhoto.Visibility.FRIENDS,
            BeerPhoto.Visibility.PUBLIC,
        ):
            precondition = ugc_consent_precondition(request)
            if precondition is not None:
                return precondition
        contest = current_photo_contest()
        pub_identity = resolve_pub_identity(
            data.get("pub_cache_key") or "",
            data.get("pub_name") or "",
            city=data.get("pub_city") or "",
        )

        def _existing_response(photo_pk: int) -> Response:
            fresh = _beer_photo_queryset(contest).get(pk=photo_pk)
            return Response(
                {"photo": BeerPhotoSerializer(fresh, context={"request": request}).data},
                status=status.HTTP_200_OK,
            )

        # A fast idempotent retry must still participate in the same
        # Account -> Evening lock order as a new upload. Otherwise login can
        # merge away a just-resolved parent before this row fills its FK.
        try:
            with transaction.atomic():
                account = (
                    Account.objects.select_for_update()
                    .filter(pk=request.user.pk, status=Account.Status.ACTIVE)
                    .first()
                )
                if account is None:
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                # A delete-by-client marker wins over every later native-upload
                # replay, including one that is already stored locally.
                if BeerPhotoDeletionTombstone.objects.filter(
                    account=account,
                    client_id=data["client_id"],
                ).exists():
                    return Response(
                        {
                            "detail": gettext("Tahle fotka už byla smazaná."),
                            "code": "photo_deleted",
                        },
                        status=status.HTTP_410_GONE,
                    )
                existing = (
                    BeerPhoto.objects.select_for_update()
                    .filter(account=account, client_id=data["client_id"])
                    .first()
                )
                if existing is not None:
                    # A photo can land before its offline table create. A retry
                    # may fill only the missing association, under fresh locks.
                    if existing.party_evening_id is None and data.get("party_code"):
                        evening = _locked_party_evening_for_entry(
                            account,
                            data.get("party_code"),
                            occurred_at=existing.taken_at,
                        )
                        if evening is not None:
                            existing.party_evening = evening
                            existing.save(update_fields=["party_evening"])
                    return _existing_response(existing.pk)
        except Exception as exc:  # noqa: BLE001
            logger.error("beer_photos: retry lookup failed: %s", exc, exc_info=True)
            return _internal_error()

        # Check-then-insert without locking: two concurrent uploads can overshoot
        # the cap by a request or two, which is fine — the beer_photo_upload
        # throttle bounds the burst and the cap is a soft storage guard, not an
        # invariant worth serializing every upload for.
        if (
            BeerPhoto.objects.filter(account=request.user).count()
            >= settings.BEER_PHOTO_MAX_PER_ACCOUNT
        ):
            return Response(
                {
                    "detail": gettext("Fotodeník je plný. Smaž nejdřív nějakou starší fotku."),
                    "code": "photo_limit_reached",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        upload = request.FILES.get("image")
        if upload is None:
            return Response(
                {"detail": gettext("Chybí soubor s fotkou."), "code": "photo_missing"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            processed = process_beer_photo(upload)
        except BeerPhotoError as exc:
            return _coded_error(exc)

        taken_at = data.get("taken_at") or dj_timezone.now()
        photo = BeerPhoto(
            account=request.user,
            party_evening=None,
            client_id=data["client_id"],
            caption=data.get("caption") or "",
            pub_cache_key=pub_identity.cache_key,
            pub_name=data.get("pub_name") or "",
            pub_city=data.get("pub_city") or "",
            visibility=data.get("visibility") or BeerPhoto.Visibility.FRIENDS,
            beer_name=data.get("beer_name") or "",
            beer_key=beer_photo_key(data.get("beer_name") or ""),
            taken_at=taken_at,
        )
        # upload_to ignores the supplied name and builds the stable
        # beer-photos/<account>/<photo>.webp path from the instance's uuids.
        photo.image.save("photo.webp", processed.image, save=False)

        def _discard_unsaved_file(cleanup_account: Account | None) -> None:
            """Make even a never-committed upload durably removable."""

            try:
                cleanup_id = enqueue_beer_photo_file_deletion(
                    photo,
                    account=cleanup_account,
                )
            except Exception as exc:  # noqa: BLE001 -- best-effort fallback below
                logger.error(
                    "beer_photos: could not enqueue unsaved file cleanup (%s)",
                    type(exc).__name__,
                )
                try:
                    thumbnail_name = beer_photo_thumbnail_name(photo.image.name)
                    photo.image.delete(save=False)
                    photo.thumbnail.storage.delete(thumbnail_name)
                except Exception as storage_exc:  # noqa: BLE001
                    logger.error(
                        "beer_photos: unsaved file cleanup failed (%s)",
                        type(storage_exc).__name__,
                    )
                return
            if cleanup_id is not None:
                schedule_beer_photo_file_deletions([cleanup_id])

        try:
            store_beer_photo_thumbnail(photo, processed.thumbnail)
        except OSError as exc:
            logger.warning("beer_photos: thumbnail write failed (%s)", type(exc).__name__)

        try:
            with transaction.atomic():
                account = (
                    Account.objects.select_for_update()
                    .filter(pk=request.user.pk, status=Account.Status.ACTIVE)
                    .first()
                )
                if account is None:
                    _discard_unsaved_file(None)
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                # Serialize against delete-by-client on the same account. If
                # DELETE won while this request decoded the image, discard the
                # freshly-written file and never create the row.
                if BeerPhotoDeletionTombstone.objects.filter(
                    account=account,
                    client_id=data["client_id"],
                ).exists():
                    _discard_unsaved_file(account)
                    return Response(
                        {
                            "detail": gettext("Tahle fotka už byla smazaná."),
                            "code": "photo_deleted",
                        },
                        status=status.HTTP_410_GONE,
                    )
                existing = (
                    BeerPhoto.objects.select_for_update()
                    .filter(account=account, client_id=data["client_id"])
                    .first()
                )
                if existing is not None:
                    if existing.party_evening_id is None and data.get("party_code"):
                        evening = _locked_party_evening_for_entry(
                            account,
                            data.get("party_code"),
                            occurred_at=existing.taken_at,
                        )
                        if evening is not None:
                            existing.party_evening = evening
                            existing.save(update_fields=["party_evening"])
                    _discard_unsaved_file(account)
                    return _existing_response(existing.pk)
                photo.account = account
                photo.party_evening = _locked_party_evening_for_entry(
                    account,
                    data.get("party_code"),
                    occurred_at=photo.taken_at,
                )
                _award_first_diary_event_xp(
                    account=account,
                    event_model=BeerPhoto,
                    timestamp_field="taken_at",
                    occurred_at=photo.taken_at,
                    amount=settings.PIVAR_XP_PHOTO,
                )
                photo.save()
        except IntegrityError:
            # A concurrent retry of the same client_id won the insert race;
            # drop this request's freshly written file and return the winner.
            cleanup_account = Account.objects.filter(pk=request.user.pk).first()
            _discard_unsaved_file(cleanup_account)
            existing = BeerPhoto.objects.filter(
                account=request.user, client_id=data["client_id"]
            ).first()
            if existing is None:
                return _internal_error()
            return _existing_response(existing.pk)
        except Exception as exc:  # noqa: BLE001
            logger.error("beer_photos: upsert failed: %s", exc, exc_info=True)
            cleanup_account = Account.objects.filter(pk=request.user.pk).first()
            _discard_unsaved_file(cleanup_account)
            return _internal_error()

        fresh = _beer_photo_queryset(contest).get(pk=photo.pk)
        return Response(
            {"photo": BeerPhotoSerializer(fresh, context={"request": request}).data},
            status=status.HTTP_201_CREATED,
        )

    def delete(self, request: Request, photo_id=None, client_id=None) -> Response:
        cleanup_ids: list[int] = []
        with transaction.atomic():
            account = Account.objects.select_for_update().get(pk=request.user.pk)
            if client_id is not None:
                # Idempotent even when the upload has not committed yet. POST
                # takes the same account lock and observes this marker before
                # saving, so an ignored native abort cannot resurrect the row.
                BeerPhotoDeletionTombstone.objects.get_or_create(
                    account=account,
                    client_id=client_id,
                )
                photo = BeerPhoto.objects.filter(
                    account=account,
                    client_id=client_id,
                ).first()
                if photo is None:
                    cleanup_ids = list(
                        BeerPhotoFileDeletion.objects.filter(
                            account=account,
                            client_id=client_id,
                        ).values_list("pk", flat=True)
                    )
            else:
                photo = BeerPhoto.objects.filter(
                    account=account,
                    public_id=photo_id,
                ).first()
                if photo is None:
                    # The DB row is removed before storage cleanup. Preserve the
                    # released DELETE-by-public-id retry contract while an
                    # outbox row still owns that former public id.
                    cleanup_ids = list(
                        BeerPhotoFileDeletion.objects.filter(
                            account=account,
                            photo_public_id=photo_id,
                        ).values_list("pk", flat=True)
                    )
                    if not cleanup_ids:
                        return _photo_not_found()
                else:
                    BeerPhotoDeletionTombstone.objects.get_or_create(
                        account=account,
                        client_id=photo.client_id,
                    )

            if photo is not None:
                cleanup_id = enqueue_beer_photo_file_deletion(photo, account=account)
                if cleanup_id is not None:
                    cleanup_ids.append(cleanup_id)
                # An entry in the current OPEN contest (and its votes) CASCADE
                # away. Closed-round final_rank/wins history stays durable.
                photo.delete()

        # The public DB row is already gone. A failed storage operation keeps
        # its outbox row, is retried by this endpoint, and is also drained by
        # the worker so a transient media-volume error cannot orphan the file.
        if cleanup_ids and not retry_beer_photo_file_deletions(cleanup_ids):
            return Response(
                {
                    "detail": gettext("Fotka je skrytá, soubor ještě uklízíme."),
                    "code": "photo_cleanup_pending",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class FriendBeerPhotosView(APIView):
    """GET /v1/friends/<public_id>/beer-photos — a friend's photo diary.

    Visible ONLY with an accepted friendship, no block in either direction, an
    ACTIVE target account and ghost mode OFF (mirroring every other friend
    surface); anything else is a 404 so the endpoint never leaks whether the
    account exists. Private photos are never included.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request, public_id) -> Response:
        target = Account.objects.filter(public_id=public_id, status=Account.Status.ACTIVE).first()
        not_found = Response(
            {"detail": gettext("Tenhle profil nevidím."), "code": "profile_not_found"},
            status=status.HTTP_404_NOT_FOUND,
        )
        if target is None or target.pk == request.user.pk:
            return not_found
        # Ghost mode hides the account from every friend surface (feed, live,
        # detail) — the photo diary is no exception. Same opaque 404.
        if target.ghost_mode:
            return not_found
        if target.pk in _blocked_account_ids(request.user):
            return not_found
        if target.pk not in _accepted_friend_ids(request.user):
            return not_found

        contest = current_photo_contest()
        rows = (
            _beer_photo_queryset(contest)
            .filter(account=target, visibility__in=BEER_PHOTO_SHARED_VISIBILITIES)
            .order_by("-taken_at")[: settings.BEER_PHOTO_MAX_PER_ACCOUNT]
        )
        return Response(
            {"photos": BeerPhotoSerializer(rows, many=True, context={"request": request}).data},
            status=status.HTTP_200_OK,
        )


class FriendsBeerPhotosFeedView(APIView):
    """GET /v1/friends/beer-photos/feed — fresh photos from accepted friends."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends_dashboard"

    def get(self, request: Request) -> Response:
        friend_ids = set(_accepted_friend_ids(request.user))
        friend_ids.difference_update(_blocked_account_ids(request.user))
        cutoff = dj_timezone.now() - timedelta(days=7)
        contest = current_photo_contest()
        rows = (
            _beer_photo_queryset(contest)
            .filter(
                account_id__in=friend_ids,
                account__status=Account.Status.ACTIVE,
                account__ghost_mode=False,
                visibility__in=BEER_PHOTO_SHARED_VISIBILITIES,
                taken_at__gte=cutoff,
            )
            .select_related("account")
            .order_by("-taken_at")[:30]
        )
        return Response(
            {
                "photos": FriendsBeerPhotoFeedSerializer(
                    rows, many=True, context={"request": request}
                ).data
            },
            status=status.HTTP_200_OK,
        )


class PhotoContestView(APIView):
    """GET /v1/photo-contest — the current FotoPivař round + last results.

    The current round row is lazily get_or_create'd (deterministic 14-day
    window — see pubs.photo_contest), so no scheduler has to open rounds on
    time. Entries hide blocked (either direction) and non-ACTIVE authors;
    ``last_results`` is the most recent CLOSED round's stamped top 3.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "photo_contest"

    def get(self, request: Request) -> Response:
        contest = current_photo_contest()
        blocked_ids = _blocked_account_ids(request.user)
        context = _photo_contest_entry_context(request, contest)

        base_entries = (
            _photo_contest_entry_queryset(contest)
            .filter(account__status=Account.Status.ACTIVE)
            .exclude(account_id__in=blocked_ids)
        )
        my_entries = list(
            _photo_contest_entry_queryset(contest)
            .filter(account=request.user)
            .order_by("-created_at", "-pk")
        )
        # Released clients understand one entry; they get the newest one.
        my_entry = my_entries[0] if my_entries else None
        my_vote_entry_id = None
        if context["my_vote_entry_pk"] is not None:
            my_vote_entry_id = (
                PhotoContestEntry.objects.filter(pk=context["my_vote_entry_pk"])
                .values_list("public_id", flat=True)
                .first()
            )
        my_vote_entry_ids = [
            str(value)
            for value in PhotoContestEntry.objects.filter(
                pk__in=context["my_vote_entry_pks"]
            ).values_list("public_id", flat=True)
        ]
        order_top = request.query_params.get("order") == "top"

        has_explicit_paging = (
            request.query_params.get("limit") is not None
            or request.query_params.get("cursor") is not None
        )

        last_results = None
        last_closed = (
            PhotoContest.objects.filter(status=PhotoContest.Status.CLOSED)
            .order_by("-period_start")
            .first()
        )
        if last_closed is not None:
            # Same author gating as the live entries above: a blocked (either
            # direction) or no-longer-ACTIVE winner is hidden from the caller's
            # results view (their stamped rank/XP stay untouched).
            winners = (
                last_closed.entries.filter(
                    final_rank__isnull=False,
                    account__status=Account.Status.ACTIVE,
                )
                .exclude(account_id__in=blocked_ids)
                .select_related("account", "photo")
                .order_by("final_rank")
            )
            last_results = {
                "contest": PhotoContestSerializer(last_closed).data,
                "winners": PhotoContestWinnerSerializer(
                    winners, many=True, context={"request": request}
                ).data,
                "my_result": _photo_contest_my_result(last_closed, request.user),
            }

        payload = {
            "contest": PhotoContestSerializer(contest).data,
            "my_entry_id": str(my_entry.public_id) if my_entry else None,
            "my_entry_photo_id": str(my_entry.photo.public_id) if my_entry else None,
            "my_vote_entry_id": str(my_vote_entry_id) if my_vote_entry_id else None,
            "my_entry_ids": [str(entry.public_id) for entry in my_entries],
            "my_vote_entry_ids": my_vote_entry_ids,
            "last_results": last_results,
        }
        if not has_explicit_paging:
            # Legacy contract: unchanged shape, first 100 newest visible entries.
            # ``order=top`` (new look "Vedou") ranks the same slice by rundas.
            ordering = ("-vote_count", "created_at", "pk") if order_top else ("-created_at",)
            entries = base_entries.order_by(*ordering)[:100]
            payload["entries"] = PhotoContestEntrySerializer(
                entries, many=True, context=context
            ).data
            return Response(payload, status=status.HTTP_200_OK)

        try:
            rows, page_meta = _optional_snapshot_page(request, base_entries, max_limit=100)
        except ValueError:
            return Response(
                {"detail": gettext("Neplatné parametry stránkování."), "code": "invalid_params"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        payload["entries"] = PhotoContestEntrySerializer(rows, many=True, context=context).data
        payload.update(page_meta)
        payload["visible_entry_count"] = base_entries.count()
        payload["my_entry"] = (
            PhotoContestEntrySerializer(my_entry, context=context).data if my_entry else None
        )
        return Response(payload, status=status.HTTP_200_OK)


class PhotoContestEntryView(APIView):
    """POST/DELETE /v1/photo-contest/entries — enter / withdraw the current round.

    Entering is an EXPLICIT visibility opt-in: the entered photo is shown to
    every contest viewer for that round regardless of the photo's own
    ``visibility`` setting (the entry itself is what grants that visibility).
    A request without ``add`` replaces the account's previous entries of the
    round and drops their collected votes.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "photo_contest"

    def post(self, request: Request) -> Response:
        serializer = PhotoContestEnterSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition
        if not request.user.nickname:
            return Response(
                {
                    "detail": gettext("Nejdřív si nastav přezdívku, ať soutěžíš pod jménem."),
                    "code": "nickname_required",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Own photos only; a foreign/unknown id gets one opaque 400 so the
        # endpoint never confirms someone else's photo exists.
        photo = BeerPhoto.objects.filter(
            account=request.user, public_id=serializer.validated_data["photo_id"]
        ).first()
        if photo is None:
            return Response(
                {"detail": gettext("Tuhle fotku nevidím."), "code": "photo_not_found"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        contest = current_photo_contest()
        add = serializer.validated_data.get("add", False)
        try:
            with transaction.atomic():
                Account.objects.select_for_update().filter(pk=request.user.pk).first()
                existing = PhotoContestEntry.objects.filter(contest=contest, photo=photo).first()
                if add and existing is not None:
                    entry = existing
                else:
                    # Released clients: replace semantics, the old entries
                    # (and their votes) go away.
                    if not add:
                        PhotoContestEntry.objects.filter(
                            contest=contest, account=request.user
                        ).delete()
                    entry = PhotoContestEntry.objects.create(
                        contest=contest, photo=photo, account=request.user
                    )
        except Exception as exc:  # noqa: BLE001
            logger.error("photo_contest: enter failed: %s", exc, exc_info=True)
            return _internal_error()

        fresh = _photo_contest_entry_queryset(contest).get(pk=entry.pk)
        return Response(
            {
                "entry": PhotoContestEntrySerializer(
                    fresh, context=_photo_contest_entry_context(request, contest)
                ).data
            },
            status=status.HTTP_201_CREATED,
        )

    def delete(self, request: Request) -> Response:
        contest = current_photo_contest()
        PhotoContestEntry.objects.filter(contest=contest, account=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PhotoContestVoteView(APIView):
    """POST/DELETE /v1/photo-contest/vote — one movable vote per round.

    This is the released-client contract: POST leaves the caller with exactly
    one runda in the current round (voting again MOVES it); DELETE clears all
    of the caller's rundas in the round. The new look gives and takes rundas
    per entry through /v1/photo-contest/entries/<id>/round. Idempotent and safe
    for offline retries.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "photo_contest"

    def post(self, request: Request) -> Response:
        serializer = PhotoContestVoteSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        contest = current_photo_contest()
        entry = (
            PhotoContestEntry.objects.select_related("account")
            .filter(contest=contest, public_id=serializer.validated_data["entry_id"])
            .first()
        )
        # An entry the read path hides from this caller (blocked either way or
        # a non-ACTIVE author) is unvotable with the same opaque not-found.
        if (
            entry is None
            or entry.account.status != Account.Status.ACTIVE
            or entry.account_id in _blocked_account_ids(request.user)
        ):
            return Response(
                {"detail": gettext("Tahle soutěžní fotka tu není."), "code": "entry_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if entry.account_id == request.user.pk:
            return Response(
                {"detail": gettext("Pro vlastní fotku hlasovat nemůžeš."), "code": "cannot_vote_own"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            with transaction.atomic():
                Account.objects.select_for_update().filter(pk=request.user.pk).first()
                PhotoContestVote.objects.filter(contest=contest, voter=request.user).exclude(
                    entry=entry
                ).delete()
                PhotoContestVote.objects.get_or_create(
                    contest=contest,
                    voter=request.user,
                    entry=entry,
                )
        except Exception as exc:  # noqa: BLE001
            logger.error("photo_contest: vote failed: %s", exc, exc_info=True)
            return _internal_error()
        votes = PhotoContestVote.objects.filter(entry=entry).count()
        return Response(
            {"entry_id": str(entry.public_id), "votes": votes},
            status=status.HTTP_200_OK,
        )

    def delete(self, request: Request) -> Response:
        contest = current_photo_contest()
        PhotoContestVote.objects.filter(contest=contest, voter=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class FriendBlockView(APIView):
    """POST/GET /v1/friends/blocks and DELETE /v1/friends/blocks/<account_id> — safety."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def post(self, request: Request) -> Response:
        serializer = FriendBlockRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        target = Account.objects.filter(public_id=serializer.validated_data["account_id"]).first()
        if target is None:
            return Response(
                {"detail": gettext("Profil se nepodařilo najít."), "code": "profile_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if target.pk == request.user.pk:
            return Response(
                {"detail": gettext("Sám sebe zablokovat nejde."), "code": "self_block"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            with transaction.atomic():
                locked_accounts = {
                    account.pk: account
                    for account in Account.objects.select_for_update()
                    .filter(pk__in=sorted((request.user.pk, target.pk)))
                    .order_by("pk")
                }
                blocker = locked_accounts.get(request.user.pk)
                target = locked_accounts.get(target.pk)
                if blocker is None or blocker.status != Account.Status.ACTIVE:
                    return Response(
                        {"detail": gettext("Účet se mezitím změnil."), "code": "auth"},
                        status=status.HTTP_409_CONFLICT,
                    )
                if target is None or target.status != Account.Status.ACTIVE:
                    return Response(
                        {"detail": gettext("Profil se nepodařilo najít."), "code": "profile_not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )
                FriendBlock.objects.get_or_create(blocker=blocker, blocked=target)
                # A block severs the friendship both ways, so the target drops out
                # of every list immediately — but DECLINED rows are preserved so a
                # block→unblock cycle can't wipe the anti-harassment decline
                # cooldown (a DECLINED row appears in no user-visible list, so
                # keeping it doesn't weaken the block).
                Friendship.objects.filter(
                    Q(requester=blocker, recipient=target)
                    | Q(requester=target, recipient=blocker)
                ).exclude(status=Friendship.Status.DECLINED).delete()
                Follow.objects.filter(
                    Q(follower=blocker, target=target)
                    | Q(follower=target, target=blocker)
                ).delete()
        except Exception as exc:  # noqa: BLE001
            logger.error("friends: block failed: %s", exc, exc_info=True)
            return _internal_error()

        return Response({"blocked": True}, status=status.HTTP_200_OK)

    def get(self, request: Request) -> Response:
        try:
            rows, page = _optional_snapshot_page(
                request,
                FriendBlock.objects.filter(blocker=request.user).select_related("blocked"),
            )
        except ValueError:
            return Response(
                {"detail": "Invalid pagination."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        blocked_accounts = [row.blocked for row in rows]
        return Response(
            {
                "blocked": FriendProfileSerializer(
                    blocked_accounts,
                    many=True,
                    context=_friend_profile_context(request),
                ).data,
                **page,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request: Request, account_id) -> Response:
        # Idempotent unblock; never auto-refriends.
        target = Account.objects.filter(public_id=account_id).first()
        if target is not None:
            FriendBlock.objects.filter(blocker=request.user, blocked=target).delete()
        return Response({"unblocked": True}, status=status.HTTP_200_OK)


class FollowView(APIView):
    """POST /v1/follows."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "follows"

    @staticmethod
    def _error(code: str, detail: str, response_status: int) -> Response:
        return Response(
            {"ok": False, "code": code, "detail": detail},
            status=response_status,
        )

    def post(self, request: Request) -> Response:
        raw_account_id = request.data.get("account_id")
        try:
            account_id = uuid.UUID(str(raw_account_id))
        except TypeError, ValueError, AttributeError:
            return self._error(
                "invalid_account_id",
                gettext("Vyber účet, který chceš sledovat."),
                status.HTTP_400_BAD_REQUEST,
            )

        target = Account.objects.filter(
            public_id=account_id,
            status=Account.Status.ACTIVE,
        ).first()
        if target is None:
            return self._error(
                "profile_not_found",
                gettext("Profil se nepodařilo najít."),
                status.HTTP_404_NOT_FOUND,
            )
        if target.pk == request.user.pk:
            return self._error(
                "self_follow",
                gettext("Sám sebe sledovat nemusíš."),
                status.HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            locked_accounts = {
                account.pk: account
                for account in Account.objects.select_for_update()
                .filter(pk__in=sorted((request.user.pk, target.pk)))
                .order_by("pk")
            }
            follower = locked_accounts.get(request.user.pk)
            target = locked_accounts.get(target.pk)
            if follower is None or follower.status != Account.Status.ACTIVE:
                return self._error(
                    "auth",
                    gettext("Účet se mezitím změnil."),
                    status.HTTP_409_CONFLICT,
                )
            if target is None or target.status != Account.Status.ACTIVE:
                return self._error(
                    "profile_not_found",
                    gettext("Profil se nepodařilo najít."),
                    status.HTTP_404_NOT_FOUND,
                )
            if FriendBlock.objects.filter(
                Q(blocker=follower, blocked=target) | Q(blocker=target, blocked=follower)
            ).exists():
                return self._error(
                    "blocked",
                    gettext("Tenhle profil sledovat nejde."),
                    status.HTTP_403_FORBIDDEN,
                )
            if not target.is_public:
                return self._error(
                    "private_profile",
                    gettext("Soukromý profil sledovat nejde."),
                    status.HTTP_403_FORBIDDEN,
                )
            Follow.objects.get_or_create(follower=follower, target=target)
        return Response({"ok": True}, status=status.HTTP_201_CREATED)


class FollowDetailView(APIView):
    """DELETE /v1/follows/<account_id>."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "follows"

    def delete(self, request: Request, account_id) -> Response:
        target = Account.objects.filter(public_id=account_id).first()
        if target is not None:
            Follow.objects.filter(follower=request.user, target=target).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class FriendInviteView(APIView):
    """GET /v1/friends/invite — my reusable, opaque invite code + deep link.

    Reuses the account's current non-revoked, non-expired code (one active code
    per account) and mints a fresh one only when none is live. The code carries no
    PII; identity resolves server-side only after the scanner authenticates.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def get(self, request: Request) -> Response:
        now = dj_timezone.now()
        code_row = (
            FriendInviteCode.objects.filter(account=request.user, revoked=False, expires_at__gt=now)
            .order_by("-created_at")
            .first()
        )
        if code_row is None:
            code_row = self._mint(request.user, now)
            if code_row is None:
                return _internal_error()
        return Response(FriendInviteSerializer(code_row).data, status=status.HTTP_200_OK)

    @staticmethod
    def _mint(account: Account, now) -> FriendInviteCode | None:
        ttl = timedelta(days=settings.FRIEND_INVITE_TTL_DAYS)
        # ~72 bits of entropy — collisions are astronomically unlikely, but retry
        # a few times defensively before giving up.
        for _ in range(5):
            code = secrets.token_urlsafe(9)
            try:
                with transaction.atomic():
                    return FriendInviteCode.objects.create(
                        account=account, code=code, expires_at=now + ttl
                    )
            except IntegrityError:
                continue
        return None


_INVITE_MUTUAL_FRIENDS_SHOWN = 3


class FriendInviteResolveView(APIView):
    """GET /v1/friends/invite/<code> — resolve a code to the inviter (no request sent).

    Powers the claim screen ("@Pepa tě zve do party"). A block in either direction
    resolves as invalid (no leak). A user's own code still resolves as valid so the
    client can show "to je tvůj kód".
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def get(self, request: Request, code) -> Response:
        now = dj_timezone.now()
        code_row = FriendInviteCode.objects.select_related("account").filter(code=code).first()
        if code_row is None:
            return Response(
                {"detail": gettext("Pozvánku neznám."), "code": "invite_invalid"},
                status=status.HTTP_404_NOT_FOUND,
            )
        inviter = code_row.account
        if not _is_active_account(inviter) or inviter.id in _blocked_account_ids(request.user):
            return Response(
                {"detail": gettext("Pozvánku neznám."), "code": "invite_invalid"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if code_row.revoked or code_row.expires_at <= now:
            return Response(
                {"detail": gettext("Pozvánka už vypršela."), "code": "invite_expired"},
                status=status.HTTP_404_NOT_FOUND,
            )
        context = _friend_profile_context(request)
        public_stats = None
        if inviter.is_public:
            stats = derive_account_public_stats(inviter, is_friend=False)
            public_stats = {
                **stats,
                "badge_progress": derive_account_public_badge_progress(inviter, stats),
            }
        mutual_ids = []
        if inviter.pk != request.user.pk:
            blocked = _blocked_account_ids(request.user)
            mutual_ids = [
                account_id
                for account_id in set(_accepted_friend_ids(inviter))
                & set(_accepted_friend_ids(request.user))
                if account_id not in blocked
            ]
        mutual_shown = Account.objects.filter(pk__in=mutual_ids).order_by("nickname", "pk")[
            :_INVITE_MUTUAL_FRIENDS_SHOWN
        ]
        return Response(
            {
                "valid": True,
                "expired": False,
                "inviter": FriendProfileSerializer(inviter, context=context).data,
                # Only what the inviter's public profile already shows.
                "public_stats": public_stats,
                "mutual_friends": {
                    "count": len(mutual_ids),
                    "profiles": FriendProfileSerializer(
                        mutual_shown, many=True, context=context
                    ).data,
                },
            },
            status=status.HTTP_200_OK,
        )


class FriendSettingsView(APIView):
    """GET/PATCH /v1/friends/settings — ghost mode + quiet-hours preferences."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def get(self, request: Request) -> Response:
        return Response(_friend_settings_payload(request.user), status=status.HTTP_200_OK)

    def patch(self, request: Request) -> Response:
        serializer = FriendSettingsPatchSerializer(data=request.data)
        if not serializer.is_valid():
            code = (
                "invalid_hour"
                if "quiet_hours_start" in serializer.errors
                or "quiet_hours_end" in serializer.errors
                else "invalid_settings"
            )
            return Response(
                {"detail": gettext("Nastavení se nepodařilo uložit."), "code": code},
                status=status.HTTP_400_BAD_REQUEST,
            )

        account = request.user
        update_fields: list[str] = []
        data = serializer.validated_data

        if "ghost_mode" in data:
            account.ghost_mode = data["ghost_mode"]
            update_fields.append("ghost_mode")
        if "share_drinks_with_parta" in data:
            account.share_drinks_with_parta = data["share_drinks_with_parta"]
            update_fields.append("share_drinks_with_parta")
        if "share_spend_with_parta" in data:
            account.share_spend_with_parta = data["share_spend_with_parta"]
            update_fields.append("share_spend_with_parta")
        if "quiet_hours_enabled" in data:
            account.quiet_hours_enabled = data["quiet_hours_enabled"]
            update_fields.append("quiet_hours_enabled")
        for key in ("quiet_hours_start", "quiet_hours_end"):
            if key in data:
                setattr(account, key, data[key])
                update_fields.append(key)

        if update_fields:
            account.save(update_fields=update_fields)
        return Response(_friend_settings_payload(account), status=status.HTTP_200_OK)


class FriendNotificationReadView(APIView):
    """POST /v1/friends/notifications/read — mark selected or all notifications read."""

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "friends"

    def post(self, request: Request) -> Response:
        serializer = FriendNotificationReadSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        ids = serializer.validated_data.get("ids")
        queryset = FriendNotification.objects.filter(recipient=request.user, read_at__isnull=True)
        if ids is not None:
            queryset = queryset.filter(public_id__in=ids)
        updated = queryset.update(read_at=dj_timezone.now())
        return Response({"marked_read": updated}, status=status.HTTP_200_OK)


def _globally_reported_pub_cache_keys(cache_keys: set[str]) -> set[str]:
    """Return pub cells backed by reports from enough independent accounts.

    A reporting installation hides its own report locally. Shared reads only
    trust a quorum, counted dynamically so deactivating a report or account
    restores the pub immediately. Reasons intentionally share one vote pool:
    one account still counts once even if it submitted both supported reasons.
    """

    if not cache_keys:
        return set()
    threshold = max(
        2,
        int(getattr(settings, "PUB_REPORT_GLOBAL_HIDE_THRESHOLD", 3)),
    )
    return set(
        PubReport.objects.filter(
            trusted_account_q("account__"),
            active=True,
            cache_key__in=cache_keys,
        )
        .values("cache_key")
        .annotate(reporter_count=Count("account_id", distinct=True))
        .filter(reporter_count__gte=threshold)
        .values_list("cache_key", flat=True)
    )


class BlockedPubReportsView(APIView):
    """
    GET /v1/pub-reports/blocked?lat=...&lng=...&radius_km=...

    Return active reports near the user. This intentionally stays unauthenticated
    so filtering still works before or without a recovered anonymous account.
    """

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_reads"

    def get(self, request: Request) -> Response:
        serializer = PubReportBlockedQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        lat = data["lat"]
        lng = data["lng"]
        radius_km = data.get("radius_km") or DEFAULT_BLOCKED_REPORT_RADIUS_KM
        pagination_requested = "limit" in data or "cursor" in data
        limit = data.get("limit", 100)
        cursor = data.get("cursor")

        lat_delta = radius_km / 111.0
        lng_delta = radius_km / (111.0 * max(math.cos(math.radians(lat)), 0.01))
        cosine_angle = Sin(Radians(Value(lat))) * Sin(Radians(F("lat"))) + Cos(
            Radians(Value(lat))
        ) * Cos(Radians(F("lat"))) * Cos(Radians(F("lng") - Value(lng)))
        distance_km = ExpressionWrapper(
            Value(6371.0)
            * ACos(
                Least(
                    Value(1.0),
                    Greatest(Value(-1.0), cosine_angle),
                )
            ),
            output_field=FloatField(),
        )

        nearby_reports = (
            PubReport.objects.filter(
                trusted_account_q("account__"),
                active=True,
                lat__gte=lat - lat_delta,
                lat__lte=lat + lat_delta,
                lng__gte=lng - lng_delta,
                lng__lte=lng + lng_delta,
            )
            .annotate(distance_km=distance_km)
            .filter(
                distance_km__lte=radius_km,
            )
            .order_by()
        )
        threshold = max(
            2,
            int(getattr(settings, "PUB_REPORT_GLOBAL_HIDE_THRESHOLD", 3)),
        )
        qualified_cache_keys = (
            PubReport.objects.filter(
                trusted_account_q("account__"),
                active=True,
                cache_key__in=Subquery(nearby_reports.values("cache_key")),
            )
            .values("cache_key")
            .annotate(reporter_count=Count("account_id", distinct=True))
            .filter(reporter_count__gte=threshold)
            .values("cache_key")
        )
        representative_ids = (
            nearby_reports.filter(cache_key__in=Subquery(qualified_cache_keys))
            .values("cache_key")
            .annotate(representative_id=Max("id"))
            .values("representative_id")
        )
        reports_queryset = PubReport.objects.filter(id__in=Subquery(representative_ids)).order_by(
            "-id"
        )
        if cursor is not None:
            reports_queryset = reports_queryset.filter(id__lt=cursor)
        if pagination_requested:
            scanned = list(reports_queryset[: limit + 1])
            has_more = len(scanned) > limit
            reports = scanned[:limit]
        else:
            reports = list(reports_queryset)
            has_more = False

        blocked = []
        seen: set[str] = set()
        for report in reports:
            if _haversine_km(lat, lng, report.lat, report.lng) > radius_km:
                continue
            if report.cache_key in seen:
                continue
            seen.add(report.cache_key)
            blocked.append(
                {
                    "cache_key": report.cache_key,
                    "external_id": report.external_id,
                    "reason": report.reason,
                }
            )

        response_body = BlockedPubsResponseSerializer({"blocked": blocked}).data
        if pagination_requested:
            response_body.update(
                {
                    "next_cursor": reports[-1].id if has_more and reports else None,
                    "truncated": has_more,
                }
            )
        return Response(
            response_body,
            status=status.HTTP_200_OK,
        )


def _user_added_pub_item(pub: UserAddedPub) -> dict:
    """Return a Mapy-suggest-shaped item for the mobile client's existing parser."""

    regional_structure = []
    if pub.address:
        regional_structure.append({"name": pub.address, "type": "regional.street"})
    if pub.city:
        regional_structure.append({"name": pub.city, "type": "regional.municipality"})

    item = {
        "name": pub.name,
        "label": "Hospoda",
        "position": {"lat": pub.lat, "lon": pub.lng},
        "regionalStructure": regional_structure,
        "source": "community",
    }
    if pub.address:
        item["location"] = pub.address
    elif pub.city:
        item["location"] = pub.city
    return item


# Upper bounds on the user-added pubs mixed into one /v1/pubs/near response.
# A bounding-box query can match an unbounded number of rows (an attacker can
# POST ~20 pubs/min), so cap how many we scan and how many we ultimately return.
# We scan a generous prefix, compute the haversine distance, then keep only the
# nearest MAX so the rows we drop are the most distant ones, not arbitrary ones.
_USER_ADDED_SCAN_LIMIT = 200
_USER_ADDED_MAX_RESULTS = 50
_COMMUNITY_PUB_SCAN_LIMIT = 200
_COMMUNITY_PUB_MAX_RESULTS = 50
_BEER_BRAND_SCAN_LIMIT = 200
_BEER_BRAND_MAX_RESULTS = 50
# Free-text beer search reads menus in Python, so it scans a wider but still
# bounded set of the nearest pubs with a menu.
_BEER_NAME_SCAN_LIMIT = 1000
_PRICE_INDEX_SCAN_LIMIT = 900
_PRICE_INDEX_MAX_RESULTS = 300
# Treat venues inside the same short walking-distance band as similarly close.
# A confirmed pub should win over an ambiguous restaurant-like result inside the
# band, while distance remains authoritative across bands.
_PUB_RELEVANCE_DISTANCE_BAND_KM = 0.25


def _directory_relevance_rank(
    distance_km: float,
    venue_kind: str,
    discovery_kind: str,
    pk: int,
) -> tuple:
    discovery_rank = 0 if discovery_kind == PubDirectory.DiscoveryKind.PUB else 1
    venue_rank = 0 if venue_kind == PubHours.VenueKind.PUB else 1
    distance_band = int(distance_km / _PUB_RELEVANCE_DISTANCE_BAND_KM)
    return discovery_rank, distance_band, venue_rank, distance_km, pk


def _nearest_rows(
    queryset,
    lat: float,
    lng: float,
    radius_km: float,
    *,
    tiebreak: str,
    scan_limit: int,
    max_results: int,
):
    """Bounding-box prefilter + haversine refine for a lat/lng-bearing model.

    The queryset must already carry its own filters (e.g. ``active=True``) and
    expose float ``lat``/``lng`` fields. We annotate a cheap planar distance for a
    DB-side order, scan at most ``scan_limit`` rows, refine to the true circle by
    haversine, and return the nearest ``max_results`` rows (nearest first). The
    scan/result caps keep a flood of rows from inflating the response.
    """
    lat_delta = radius_km / 111.0
    lng_scale = max(math.cos(math.radians(lat)), 0.01)
    lng_delta = radius_km / (111.0 * lng_scale)
    lat_distance = F("lat") - Value(lat)
    lng_distance = (F("lng") - Value(lng)) * Value(lng_scale)
    distance_score = ExpressionWrapper(
        lat_distance * lat_distance + lng_distance * lng_distance,
        output_field=FloatField(),
    )

    rows = (
        queryset.filter(
            lat__gte=lat - lat_delta,
            lat__lte=lat + lat_delta,
            lng__gte=lng - lng_delta,
            lng__lte=lng + lng_delta,
        )
        .annotate(distance_score=distance_score)
        .order_by("distance_score", tiebreak)[:scan_limit]
    )

    within = []
    for row in rows:
        distance = _haversine_km(lat, lng, row.lat, row.lng)
        if distance <= radius_km:
            within.append((distance, row))

    within.sort(key=lambda pair: pair[0])
    return [row for _, row in within[:max_results]]


def _nearby_user_added_pub_items(lat: float, lng: float, radius_km: float) -> list[dict]:
    """Active user-added pubs within the requested circle, as suggest items.

    Bounded: at most _USER_ADDED_SCAN_LIMIT rows are scanned and at most
    _USER_ADDED_MAX_RESULTS (nearest first) are returned, so a flood of added
    pubs cannot inflate the response.
    """
    pubs = _nearest_rows(
        UserAddedPub.objects.filter(active=True),
        lat,
        lng,
        radius_km,
        tiebreak="-updated_at",
        scan_limit=_USER_ADDED_SCAN_LIMIT,
        max_results=_USER_ADDED_MAX_RESULTS,
    )
    return [_user_added_pub_item(pub) for pub in pubs]


def _pub_beer_brand_item(link: PubBeerBrand) -> dict:
    item = {
        "name": link.name,
        "label": "Hospoda",
        "position": {"lat": link.lat, "lon": link.lng},
        "source": "beer_signal",
        "beerBrand": {
            "slug": link.brand_key,
            "name": link.brand_name,
            "source": link.source,
        },
    }
    if link.external_id:
        item["id"] = link.external_id
    if link.city:
        item["regionalStructure"] = [
            {"name": link.city, "type": "regional.municipality"},
        ]
        item["location"] = link.city
    return item


def _pub_community_item(pub: PubCommunityData | PubExternalBeerMenu) -> dict:
    """Mapy-shaped fallback for a pub confirmed through community activity."""
    item = {
        "name": pub.name,
        "label": "Hospoda",
        "position": {"lat": pub.lat, "lon": pub.lng},
        "source": "community_signal",
    }
    # Imported menus carry no provider id; the name and cell identify them.
    external_id = getattr(pub, "external_id", "")
    if external_id:
        item["id"] = external_id
    if pub.city:
        item["regionalStructure"] = [
            {"name": pub.city, "type": "regional.municipality"},
        ]
        item["location"] = pub.city
    return item


def _pub_amenity_item(amenity: PubAmenity) -> dict:
    """Mapy-shaped fallback item backed by a community amenity aggregate."""
    item = {
        "name": amenity.name,
        "label": "Hospoda",
        "position": {"lat": amenity.lat, "lon": amenity.lng},
        "source": "amenity_signal",
    }
    if amenity.external_id:
        item["id"] = amenity.external_id
    if amenity.city:
        item["regionalStructure"] = [
            {"name": amenity.city, "type": "regional.municipality"},
        ]
        item["location"] = amenity.city
    return item


def _item_cache_key(item: dict) -> str:
    pos = item.get("position") or {}
    lat = pos.get("lat")
    lng = pos.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return ""
    return geohash8(float(lat), float(lng))


def _attach_google_place_ids(items: list[dict]) -> None:
    """Attach additive `googlePlaceId` to already-copied nearby items in place."""
    wanted: dict[int, tuple[str, str]] = {}
    for index, item in enumerate(items):
        cache_key = _item_cache_key(item)
        name_key = normalize_pub_name(str(item.get("name") or ""))
        if cache_key and name_key:
            wanted[index] = (cache_key, name_key)
    if not wanted:
        return
    matches = {
        (cache_key, name_key): google_place_id
        for cache_key, name_key, google_place_id in PubGooglePlace.objects.filter(
            cache_key__in={identity[0] for identity in wanted.values()}
        ).values_list("cache_key", "name_key", "google_place_id")
    }
    for index, identity in wanted.items():
        place_id = matches.get(identity)
        if place_id:
            items[index]["googlePlaceId"] = place_id

    unresolved_canonical_ids = {
        str(item["canonicalPubId"])
        for item in items
        if item.get("canonicalPubId") and not item.get("googlePlaceId")
    }
    if not unresolved_canonical_ids:
        return
    alias_rows = list(
        PubAlias.objects.filter(
            canonical_pub__public_id__in=unresolved_canonical_ids,
            active=True,
        )
        .order_by("-is_primary", "id")
        .values_list(
            "canonical_pub__public_id",
            "cache_key",
            "name_key",
        )
    )
    alias_place_ids = {
        (row.cache_key, row.name_key): row.google_place_id
        for row in PubGooglePlace.objects.filter(
            cache_key__in={cache_key for _, cache_key, _ in alias_rows}
        ).only("cache_key", "name_key", "google_place_id")
    }
    place_by_canonical: dict[str, str] = {}
    for canonical_id, cache_key, name_key in alias_rows:
        place_id = alias_place_ids.get((cache_key, name_key))
        if place_id:
            place_by_canonical.setdefault(str(canonical_id), place_id)
    for item in items:
        canonical_id = str(item.get("canonicalPubId") or "")
        if canonical_id and not item.get("googlePlaceId"):
            place_id = place_by_canonical.get(canonical_id)
            if place_id:
                item["googlePlaceId"] = place_id


def _item_external_id(item: dict) -> str | None:
    external_id = item.get("id")
    if isinstance(external_id, str) and external_id.strip():
        return external_id.strip()

    pos = item.get("position") or {}
    lat = pos.get("lat")
    lng = pos.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
        return None
    return f"mapy:{float(lat):.5f},{float(lng):.5f}"


def _is_coordinate_external_id(external_id: str | None) -> bool:
    if not external_id:
        return False
    return re.fullmatch(r"mapy:-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?", external_id) is not None


def _with_pub_name_corrections(items: list[dict]) -> list[dict]:
    """Apply active display-name corrections to Mapy-shaped nearby items."""

    if not items:
        return items

    cache_keys = {_item_cache_key(item) for item in items}
    cache_keys.discard("")
    # Coordinate ids only ever match through their cache key below, so
    # querying them would just double the IN list for directory items.
    external_ids = {
        external_id
        for item in items
        if (external_id := _item_external_id(item))
        and not _is_coordinate_external_id(external_id)
    }
    if not cache_keys and not external_ids:
        return items

    corrections = (
        PubNameCorrection.objects.filter(active=True)
        .filter(Q(cache_key__in=cache_keys) | Q(external_id__in=external_ids))
        .order_by("updated_at", "id")
    )
    external_corrections: dict[str, list[tuple[int, PubNameCorrection, str]]] = {}
    cache_key_corrections: dict[str, list[tuple[int, PubNameCorrection, str]]] = {}
    for order, correction in enumerate(corrections):
        name = correction.suggested_name.strip()
        if not name:
            continue
        entry = (order, correction, name)
        if correction.cache_key:
            cache_key_corrections.setdefault(correction.cache_key, []).append(entry)
        if correction.external_id and not _is_coordinate_external_id(correction.external_id):
            external_corrections.setdefault(correction.external_id, []).append(entry)

    if not cache_key_corrections and not external_corrections:
        return items

    corrected_items: list[dict] = []
    for item in items:
        external_id = _item_external_id(item)
        cache_key = _item_cache_key(item)
        current_name = str(item.get("name") or "")
        candidate_entries: dict[int, tuple[int, PubNameCorrection, str]] = {}
        if external_id:
            for entry in external_corrections.get(external_id, []):
                candidate_entries[entry[0]] = entry
        if cache_key:
            for entry in cache_key_corrections.get(cache_key, []):
                candidate_entries.setdefault(entry[0], entry)
        for _, correction, suggested_name in sorted(
            candidate_entries.values(), key=lambda entry: entry[0]
        ):
            has_strong_external_match = (
                bool(correction.external_id)
                and not _is_coordinate_external_id(correction.external_id)
                and correction.external_id == external_id
            )
            has_name_checked_place_match = correction.cache_key == cache_key and names_match(
                correction.original_name, current_name
            )
            if has_strong_external_match or has_name_checked_place_match:
                current_name = suggested_name
        if not current_name or current_name == item.get("name"):
            corrected_items.append(item)
            continue
        corrected = {**item, "name": current_name}
        corrected_items.append(corrected)
    return corrected_items


def _nearby_pub_beer_brand_items(
    *,
    brand_keys: list[str],
    lat: float,
    lng: float,
    radius_km: float,
) -> tuple[list[dict], set[str]]:
    """Known pubs serving ANY selected brand, based on local public signals."""
    links = _nearest_rows(
        PubBeerBrand.objects.filter(active=True, brand_key__in=brand_keys),
        lat,
        lng,
        radius_km,
        tiebreak="-last_seen_at",
        scan_limit=_BEER_BRAND_SCAN_LIMIT,
        max_results=_BEER_BRAND_MAX_RESULTS,
    )
    # A pub serving two selected brands has two signal rows. Preserve nearest
    # order but put one map item on the wire; the filter contract, not this
    # preview field, carries the complete selected set.
    unique_links: dict[str, PubBeerBrand] = {}
    for link in links:
        unique_links.setdefault(link.cache_key, link)
    return (
        [_pub_beer_brand_item(link) for link in unique_links.values()],
        set(unique_links),
    )


def _nearby_menu_rows(
    *, lat: float, lng: float, radius_km: float
) -> list[PubCommunityData | PubExternalBeerMenu]:
    """Nearby pubs with a current public beer menu, nearest first.

    Imported menus count only where no community menu exists for the same pub,
    the same precedence the pub detail uses. Reported pubs are left out.
    """
    community = _nearest_rows(
        PubCommunityData.objects.exclude(beers=[]),
        lat,
        lng,
        radius_km,
        tiebreak="-updated_at",
        scan_limit=_BEER_NAME_SCAN_LIMIT,
        max_results=_BEER_NAME_SCAN_LIMIT,
    )
    external = _nearest_rows(
        PubExternalBeerMenu.objects.filter(active=True).exclude(beers=[]),
        lat,
        lng,
        radius_km,
        tiebreak="-fetched_at",
        scan_limit=_BEER_NAME_SCAN_LIMIT,
        max_results=_BEER_NAME_SCAN_LIMIT,
    )
    if external:
        confirmed: dict[str, list[PubCommunityData]] = {}
        for row in PubCommunityData.objects.filter(
            cache_key__in={row.cache_key for row in external}
        ).filter(~Q(beers=[]) | Q(beers_updated_at__isnull=False)):
            confirmed.setdefault(row.cache_key, []).append(row)
        external = [
            row
            for row in external
            if not any(names_match(row.name, pub.name) for pub in confirmed.get(row.cache_key, []))
        ]
    rows = sorted(
        [*community, *external],
        key=lambda row: _haversine_km(lat, lng, row.lat, row.lng),
    )
    blocked_cache_keys = _globally_reported_pub_cache_keys({row.cache_key for row in rows})
    return [row for row in rows if row.cache_key not in blocked_cache_keys]


def _menu_beer_names(row: PubCommunityData | PubExternalBeerMenu) -> dict[str, str]:
    """Normalized name -> display name for each beer on a pub's current menu."""
    names: dict[str, str] = {}
    for beer in row.beers if isinstance(row.beers, list) else []:
        display = str(beer.get("name") or "").strip() if isinstance(beer, dict) else ""
        normalized = normalize_beer_text(display)
        if normalized:
            names.setdefault(normalized, display)
    return names


def _nearby_pub_beer_name_items(
    *,
    beer_name: str,
    lat: float,
    lng: float,
    radius_km: float,
) -> tuple[list[dict], set[str]]:
    """Pubs whose current menu names contain ``beer_name`` as whole words."""
    needle = f" {beer_name} "
    rows = [
        row
        for row in _nearby_menu_rows(lat=lat, lng=lng, radius_km=radius_km)
        if any(needle in f" {name} " for name in _menu_beer_names(row))
    ][:_BEER_BRAND_MAX_RESULTS]
    return [_pub_community_item(row) for row in rows], {row.cache_key for row in rows}


def _nearby_menu_beer_suggestions(
    query: str,
    *,
    lat: float,
    lng: float,
    radius_km: float,
    limit: int,
) -> list[BeerSuggestion]:
    """Beer names from nearby menus that start a word with ``query``.

    Only the searched area is used, so every suggestion finds at least one pub
    and nobody can list free-text names from the whole country. Names the
    catalog already knows exactly are left to the catalog suggestions unless an
    imported menu lists them.
    """
    normalized_query = normalize_beer_text(query)
    if len(normalized_query) < 2:
        return []
    prefix = f" {normalized_query}"
    pub_counts: dict[str, int] = {}
    displays: dict[str, str] = {}
    # Imported menus never reach the brand index, so a catalog suggestion
    # would not find those pubs; keep their names as menu suggestions.
    imported_names: set[str] = set()
    for row in _nearby_menu_rows(lat=lat, lng=lng, radius_km=radius_km):
        for name, display in _menu_beer_names(row).items():
            if prefix not in f" {name}":
                continue
            pub_counts[name] = pub_counts.get(name, 0) + 1
            displays.setdefault(name, display)
            if isinstance(row, PubExternalBeerMenu):
                imported_names.add(name)

    ranked = sorted(
        pub_counts,
        key=lambda name: (not name.startswith(normalized_query), -pub_counts[name], name),
    )
    match_cache = BeerCatalogMatchCache()
    suggestions: list[BeerSuggestion] = []
    for name in ranked:
        if (
            name not in imported_names
            and match_beer(displays[name], fuzzy=False, match_cache=match_cache) is not None
        ):
            continue
        suggestions.append(
            BeerSuggestion(slug=name, name=displays[name], kind="menu", brand_slug="", brand_name="")
        )
        if len(suggestions) >= limit:
            break
    return suggestions


def _nearby_pub_beer_kind_items(
    *,
    beer_kind: str,
    lat: float,
    lng: float,
    radius_km: float,
) -> tuple[list[dict], set[str]]:
    """Pubs with at least one beer of ``beer_kind`` on their current menu.

    A catalog beer takes its kind from the beer ranking, where people's votes
    replace the name guess. Any other beer is judged by its name alone.
    """
    rows = [
        (row, _menu_beer_names(row))
        for row in _nearby_menu_rows(lat=lat, lng=lng, radius_km=radius_km)
    ]
    match_cache = BeerCatalogMatchCache()
    product_of: dict[str, int | None] = {}
    for _, names in rows:
        for normalized, display in names.items():
            if normalized not in product_of:
                found = match_beer(display, fuzzy=False, match_cache=match_cache)
                product_of[normalized] = found.product.id if found and found.product else None
    ranked_styles = dict(
        BeerRanking.objects.filter(
            product_id__in={pid for pid in product_of.values() if pid is not None}
        ).values_list("product_id", "styles")
    )
    # Keyed by the display name: the name guess reads "12°", which normalizing drops.
    kind_of: dict[str, bool] = {}

    def is_kind(normalized: str, display: str) -> bool:
        product_id = product_of.get(normalized)
        if product_id is not None and product_id in ranked_styles:
            return beer_kind in (ranked_styles[product_id] or [])
        if display not in kind_of:
            kind_of[display] = beer_kind in classify_styles(display, [])
        return kind_of[display]

    matching = [
        row
        for row, names in rows
        if any(is_kind(name, display) for name, display in names.items())
    ][:_BEER_BRAND_MAX_RESULTS]
    return [_pub_community_item(row) for row in matching], {row.cache_key for row in matching}


def _nearby_pub_community_items(
    *,
    lat: float,
    lng: float,
    radius_km: float,
) -> list[dict]:
    """Nearby pubs missing from the imported directory but known to the community.

    Beer filters already use PubBeerBrand as a fallback. Serving the underlying
    community pub on the unfiltered path keeps a filter from making a venue
    appear out of nowhere while preserving the imported directory as primary.
    """
    rows = _nearest_rows(
        # Skip the menu and hours JSON: the map item only needs the place.
        PubCommunityData.objects.only("cache_key", "name", "lat", "lng", "city", "external_id"),
        lat,
        lng,
        radius_km,
        tiebreak="-updated_at",
        scan_limit=_COMMUNITY_PUB_SCAN_LIMIT,
        max_results=_COMMUNITY_PUB_MAX_RESULTS,
    )
    blocked_cache_keys = _globally_reported_pub_cache_keys(
        {row.cache_key for row in rows}
    )
    return [
        _pub_community_item(row)
        for row in rows
        if row.cache_key not in blocked_cache_keys
    ]


def _nearby_pub_price_indexes(
    *,
    lat: float,
    lng: float,
    radius_km: float,
) -> dict[str, PubPriceIndex]:
    """Fresh price signals within the requested circle, bounded like other joins."""
    rows = _nearest_rows(
        PubPriceIndex.objects.filter(
            active=True,
            observed_at__gt=dj_timezone.now() - timedelta(days=365),
        ),
        lat,
        lng,
        radius_km,
        tiebreak="-observed_at",
        scan_limit=_PRICE_INDEX_SCAN_LIMIT,
        max_results=_PRICE_INDEX_MAX_RESULTS,
    )
    return {row.cache_key: row for row in rows}


def _nearby_pub_amenity_items(
    *,
    amenity_keys: list[str],
    lat: float,
    lng: float,
    radius_km: float,
) -> tuple[list[dict], set[str]]:
    """Known nearby pubs whose community truth is YES for every requested key.

    Scan every facet independently, then intersect by pub identity. Per-key scans
    avoid starving a selective facet behind many rows for another one. Identity
    rather than geohash prevents two businesses in one ~38 m cell from satisfying
    different halves of an AND filter.
    """
    if not amenity_keys:
        return [], set()

    rows_by_key: dict[str, list[PubAmenity]] = {}
    identity_sets: list[set[str]] = []
    scan_limit = max(1, int(getattr(settings, "MAP_AMENITY_SCAN_LIMIT", 200)))
    confidence_floor = max(
        0.0,
        min(1.0, float(getattr(settings, "MAP_AMENITY_CONFIDENCE_FLOOR", 0.5))),
    )
    for key in amenity_keys:
        rows = _nearest_rows(
            PubAmenity.objects.filter(
                amenity_key=key,
                status=PubAmenity.Status.YES,
                confidence__gte=confidence_floor,
                # Migration 0041 conservatively backfilled pre-identity rows
                # with cache_key only. They cannot safely participate in a hard
                # multi-business filter; a fresh named vote creates the modern
                # cache_key::normalized_name identity and makes them eligible.
                pub_identity_key__contains="::",
            ),
            lat,
            lng,
            radius_km,
            tiebreak="-last_updated",
            scan_limit=scan_limit,
            max_results=scan_limit,
        )
        if not rows:
            return [], set()
        rows_by_key[key] = rows
        identity_sets.append({row.pub_identity_key for row in rows})

    matched_identities = set.intersection(*identity_sets)
    if not matched_identities:
        return [], set()
    # The first requested key supplies one representative row per matched pub;
    # every aggregate for the same identity carries the same venue metadata.
    matched = [
        row for row in rows_by_key[amenity_keys[0]] if row.pub_identity_key in matched_identities
    ]
    matched = matched[:_BEER_BRAND_MAX_RESULTS]
    return [_pub_amenity_item(row) for row in matched], {row.cache_key for row in matched}


def _filter_items_by_cache_key(items: list[dict], cache_keys: set[str]) -> list[dict]:
    if not cache_keys:
        return []
    return [item for item in items if _item_cache_key(item) in cache_keys]


def _filter_items_by_amenity_signals(
    items: list[dict],
    amenity_items: list[dict],
) -> list[dict]:
    """Filter provider items by both coarse cell and matching venue name.

    A geohash-8 cell can contain neighbouring businesses. The amenity aggregate
    uses a name-aware pub identity, so a cache-key-only join could incorrectly
    lend one venue's card terminal or foosball table to the pub next door.
    """
    signal_index = _PubMatchIndex(amenity_items)
    return [item for item in items if signal_index.matches(item)]


def _strong_item_external_id(item: dict) -> str | None:
    external_id = _item_external_id(item)
    if not external_id or _is_coordinate_external_id(external_id):
        return None
    return external_id


class _PubMatchIndex:
    """Say whether an item is the same pub as any of ``others``
    without comparing ``item`` against every row.

    A match is either two equal stable ids, or (when at least one side lacks a
    stable id) the same geohash-8 cell plus matching names. Stable ids go in a
    set and the name fallback only compares rows from the item's own cell, so
    the per-request work no longer grows with community rows x provider rows.
    ``item`` stays the left argument of ``names_match``, as in the pairwise loop.
    """

    def __init__(self, others: list[dict]) -> None:
        self._strong_ids: set[str] = set()
        self._by_cache_key: dict[str, list[tuple[str | None, str]]] = defaultdict(list)
        for other in others:
            strong_id = _strong_item_external_id(other)
            if strong_id:
                self._strong_ids.add(strong_id)
            self._by_cache_key[_item_cache_key(other)].append(
                (strong_id, str(other.get("name") or ""))
            )

    def matches(self, item: dict) -> bool:
        strong_id = _strong_item_external_id(item)
        if strong_id and strong_id in self._strong_ids:
            return True
        candidates = self._by_cache_key.get(_item_cache_key(item))
        if not candidates:
            return False
        name = str(item.get("name") or "")
        return any(
            not (strong_id and other_strong_id) and names_match(name, other_name)
            for other_strong_id, other_name in candidates
        )


def _with_pub_signal_items(signal_items: list[dict], provider_items: list[dict]) -> list[dict]:
    """Prefer local signal rows and remove matching provider copies.

    Provider coordinates can differ by a few metres, so the generic exact-coordinate
    dedupe used for user-added pubs is too strict here. Stable external ids win;
    otherwise require both the same geohash-8 cell and a matching venue name.
    """
    if not signal_items:
        return provider_items

    signal_index = _PubMatchIndex(signal_items)
    remaining_provider_items = [item for item in provider_items if not signal_index.matches(item)]
    restaurant_index = _PubMatchIndex(
        [item for item in provider_items if item.get("placeKind") == PLACE_RESTAURANT]
    )
    signal_items = [
        {**signal, "placeKind": PLACE_RESTAURANT} if restaurant_index.matches(signal) else signal
        for signal in signal_items
    ]
    return [*signal_items, *remaining_provider_items]


def _with_missing_pub_signal_items(
    signal_items: list[dict], existing_items: list[dict]
) -> list[dict]:
    """Append only community pubs that the primary sources do not already have."""
    existing_index = _PubMatchIndex(existing_items)
    missing = [signal for signal in signal_items if not existing_index.matches(signal)]
    return [*existing_items, *missing]


def _pub_near_dedupe_key(item: dict) -> str:
    """Match key for deduping community vs Mapy items.

    Casefolded name + (lat, lon) rounded to
    5 decimals (~1 m). Community items carry position.lon (not lng), same as the
    trimmed Mapy suggest items, so both sides hash identically.
    """
    pos = item.get("position") or {}
    name = (item.get("name") or "").strip().casefold()
    return f"{round(pos.get('lat', 0.0), 5)},{round(pos.get('lon', 0.0), 5)}|{name}"


def _with_canonical_pub_aliases(items: list[dict]) -> list[dict]:
    """Project retained aliases to one display pub and remove duplicate cards."""
    identities = [
        (_item_cache_key(item), normalize_pub_name(str(item.get("name") or ""))) for item in items
    ]
    cache_keys = {cache_key for cache_key, _ in identities if cache_key}
    aliases = {
        (alias.cache_key, alias.name_key): alias.canonical_pub
        for alias in PubAlias.objects.select_related("canonical_pub").filter(
            cache_key__in=cache_keys,
            active=True,
            canonical_pub__active=True,
        )
    }
    resolved_items: list[dict] = []
    seen: set[str] = set()
    for item, identity_key in zip(items, identities, strict=True):
        canonical = aliases.get(identity_key)
        if canonical is None:
            dedupe_key = f"raw:{_pub_near_dedupe_key(item)}"
            projected = item
        else:
            canonical_id = str(canonical.public_id)
            dedupe_key = f"canonical:{canonical_id}"
            projected = {
                **item,
                "name": canonical.name,
                "position": {
                    "lat": canonical.lat,
                    "lon": canonical.lng,
                },
                "canonicalPubId": canonical_id,
            }
            if canonical.city:
                projected["location"] = canonical.city
                projected["regionalStructure"] = [
                    {
                        "name": canonical.city,
                        "type": "regional.municipality",
                    }
                ]
            if canonical.external_id:
                projected["id"] = canonical.external_id
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        resolved_items.append(projected)
    return resolved_items


def _with_user_added_items(user_added_items: list[dict], mapy_items: list[dict]) -> list[dict]:
    """Prepend user-added pubs, dropping any Mapy item that duplicates one.

    Once a community-added pub also shows up in the upstream Mapy results it would
    otherwise be returned twice; drop the Mapy copy so each physical pub appears
    once. The upstream cache row itself is left untouched.
    """

    if not user_added_items:
        return mapy_items

    seen = {_pub_near_dedupe_key(item) for item in user_added_items}
    deduped_mapy = [item for item in mapy_items if _pub_near_dedupe_key(item) not in seen]
    return [*user_added_items, *deduped_mapy]


def _pub_directory_item(row: PubDirectory) -> dict:
    """Serialize a directory row to the trimmed Mapy shape used by clients."""
    country_code = row.country.lower()
    regional_structure = []
    if row.city:
        regional_structure.append({"name": row.city, "type": "regional.municipality"})
    regional_structure.append(
        {
            "name": gettext("Česko") if country_code == "cz" else gettext("Slovensko"),
            "type": "regional.country",
            "isoCode": country_code.upper(),
        }
    )
    item = {
        "name": row.name,
        # NOT translatable. "label" is the Mapy.cz category enum and the client
        # matches it against a hardcoded Czech allow-list (ALLOWED_LABELS /
        # TRUSTED_PUB_LABELS in src/data/mapyClient.ts). Translating it would
        # make every pub fall out of the parser for an English user.
        "label": (
            "Hospoda"
            if row.venue_kind == PubHours.VenueKind.PUB
            else "Restaurace a pohostinství"
        ),
        "position": {"lat": row.lat, "lon": row.lng},
        "regionalStructure": regional_structure,
    }
    if row.discovery_kind != PubDirectory.DiscoveryKind.PUB:
        item["label"] = "Bar"
        item["discoveryKind"] = row.discovery_kind
    elif place_kind_for(name=row.name) == PLACE_RESTAURANT:
        item["placeKind"] = PLACE_RESTAURANT
    return item


def _nearby_pub_directory_items(
    lat: float,
    lng: float,
    radius_km: float,
    max_items: int,
    *,
    include_other_places: bool = False,
) -> list[dict]:
    """Return nearest eligible, unreported directory rows inside a radius."""
    d_lat = radius_km / 111.0
    d_lng = radius_km / (111.0 * math.cos(math.radians(lat)))
    lng_scale = math.cos(math.radians(lat))
    lat_distance = F("lat") - Value(lat)
    lng_distance = (F("lng") - Value(lng)) * Value(lng_scale)
    distance_score = ExpressionWrapper(
        lat_distance * lat_distance + lng_distance * lng_distance,
        output_field=FloatField(),
    )
    scan_limit = max(0, max_items) * 3
    discovery_filter = Q(discovery_kind=PubDirectory.DiscoveryKind.PUB)
    if include_other_places:
        discovery_filter |= Q(
            discovery_kind__in=(
                PubDirectory.DiscoveryKind.SEASONAL_STAND,
                PubDirectory.DiscoveryKind.CAMPSITE,
                PubDirectory.DiscoveryKind.SPORTS_VENUE,
            ),
            has_beer_signal=True,
        )
    candidates = list(
        PubDirectory.objects.filter(
            discovery_filter,
            active=True,
            lat__gte=lat - d_lat,
            lat__lte=lat + d_lat,
            lng__gte=lng - d_lng,
            lng__lte=lng + d_lng,
        )
        .exclude(venue_kind=PubHours.VenueKind.NOT_PUB)
        .annotate(distance_score=distance_score)
        .order_by("distance_score", "pk")
        # Plain rows: a city scan reads up to 900 of them per request, and
        # building model instances was a large share of the response time.
        .values_list(
            "pk",
            "name",
            "lat",
            "lng",
            "cache_key",
            "city",
            "country",
            "venue_kind",
            "discovery_kind",
            named=True,
        )[:scan_limit]
    )
    if not candidates:
        return []

    reported_cache_keys = _globally_reported_pub_cache_keys({row.cache_key for row in candidates})
    nearby = [
        (_haversine_km(lat, lng, row.lat, row.lng), row)
        for row in candidates
        if row.cache_key not in reported_cache_keys
    ]
    nearby = [entry for entry in nearby if entry[0] <= radius_km]
    nearby.sort(
        key=lambda entry: _directory_relevance_rank(
            entry[0], entry[1].venue_kind, entry[1].discovery_kind, entry[1].pk
        )
    )
    return [_pub_directory_item(row) for _, row in nearby[: max(0, max_items)]]


class PubsNearView(APIView):
    """
    GET /v1/pubs/near?lat=<float>&lng=<float>&radius_km=<float, default 25>

    Local nearby-pub lookup backed by the imported CZ/SK directory, community
    additions, and any previously populated search-cache rows. This endpoint
    never calls Mapy.com. The legacy lookup endpoints remain isolated from this
    read path for compatibility with released mobile versions.

    Response 200:
        {"items": [<LegacyLocationItem>...], "cached": <bool>, "fetched_at": "<ISO>"}
    where each item keeps the released provider-neutral location shape consumed
    by the mobile filtering pipeline.

    A cache/directory miss is a successful empty response, not a 503. This is
    important for older app builds, where a 503 would trigger a direct Mapy.com
    fallback and consume the public mobile key.

    Unauthenticated by design (like BlockedPubReportsView — filtering must work
    before an account is recovered) but throttled per-IP (scope "pubs_near").
    """

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pubs_near"

    def get(self, request: Request) -> Response:
        serializer = PubsNearQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        radius_km: float = data["radius_km"]
        beer_brand_key = data.get("beer_brand") or ""
        explicit_beer_brand_keys: list[str] = data.get("beer_brands") or []
        beer_brand_keys = explicit_beer_brand_keys or ([beer_brand_key] if beer_brand_key else [])
        beer_name: str = data.get("beer_name") or ""
        beer_kind: str = data.get("beer_kind") or ""
        amenity_keys: list[str] = data.get("amenities") or []
        include_other_places: bool = data["include_other_places"]
        max_beer_filters = max(
            1,
            int(getattr(settings, "PUBS_NEAR_MAX_BEER_FILTERS", 5)),
        )
        if len(beer_brand_keys) > max_beer_filters:
            return Response(
                {
                    "beer_brands": [
                        f"At most {max_beer_filters} beer brands may be filtered at once."
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        max_amenity_filters = max(
            1,
            int(getattr(settings, "PUBS_NEAR_MAX_AMENITY_FILTERS", 5)),
        )
        if len(amenity_keys) > max_amenity_filters:
            return Response(
                {
                    "amenities": [
                        f"At most {max_amenity_filters} amenities may be filtered at once."
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        known_beer_brand_keys = set(
            BeerBrand.objects.filter(
                key__in=beer_brand_keys,
                active=True,
            ).values_list("key", flat=True)
        )
        unknown_beer_brand_keys = [
            key for key in beer_brand_keys if key not in known_beer_brand_keys
        ]
        if unknown_beer_brand_keys:
            return Response(
                {
                    "beer_brands" if explicit_beer_brand_keys else "beer_brand": [
                        f"Unknown beer brand: {key}." for key in unknown_beer_brand_keys
                    ]
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if amenity_keys:
            allowed_amenity_keys = set(
                AmenityKind.objects.filter(
                    key__in=amenity_keys,
                    active=True,
                    filter_candidate=True,
                ).values_list("key", flat=True)
            )
            unknown_amenity_keys = [key for key in amenity_keys if key not in allowed_amenity_keys]
            if unknown_amenity_keys:
                return Response(
                    {
                        "amenities": [
                            f"Unknown or unavailable amenity: {key}."
                            for key in unknown_amenity_keys
                        ]
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        def response_body(*, items: list[dict], fetched_at: str) -> dict:
            detail_inputs: list[dict] = []
            detail_indexes: list[int] = []
            for index, item in enumerate(items):
                position = item.get("position") or {}
                if (
                    item.get("name")
                    and isinstance(position.get("lat"), (int, float))
                    and isinstance(position.get("lon"), (int, float))
                ):
                    detail_inputs.append(
                        {
                            "name": item["name"],
                            "lat": position["lat"],
                            "lng": position["lon"],
                        }
                    )
                    detail_indexes.append(index)

            # Copy each item before attaching live cache data. Provider search
            # cache rows must remain raw and stable across requests.
            response_items = [dict(item) for item in items]
            _attach_google_place_ids(response_items)
            for index, detail in zip(
                detail_indexes,
                # This bulk preview keeps nextChange nullable instead of running
                # the expensive schedule transition parser for every marker.
                # /v1/pub-hours still computes it for the selected pub.
                get_cached_pub_details(detail_inputs, include_next_change=False),
                strict=True,
            ):
                if detail is not None:
                    # Nearby cards only need the classic public preview. Keep
                    # beer menus and structured community hours on /pub-hours
                    # so a 300-pin city response stays compact.
                    response_items[index]["pubDetails"] = {
                        field: detail.get(field)
                        for field in (
                            "opening_hours",
                            "isOpenNow",
                            "nextChange",
                            "status",
                            "source",
                            "rating",
                            "ratingCount",
                            "ratingLabel",
                            "hasGarden",
                            "venueKind",
                            "beer_menu_rotates",
                        )
                    }

            price_indexes = (
                _nearby_pub_price_indexes(
                    lat=data["lat"],
                    lng=data["lng"],
                    radius_km=radius_km,
                )
                if response_items
                else {}
            )
            for item in response_items:
                price = price_indexes.get(_item_cache_key(item))
                if price is None or not names_match(str(item.get("name") or ""), price.name):
                    continue
                details = item.setdefault("pubDetails", {})
                details["price"] = {
                    "czk": price.price_czk,
                    "volume_ml": price.volume_ml or 500,
                    "observed_at": price.observed_at.isoformat().replace("+00:00", "Z"),
                    "source": price.source,
                }

            body = {
                "items": response_items,
                "cached": True,
                "fetched_at": fetched_at,
            }
            if beer_brand_keys or beer_name or beer_kind or amenity_keys or include_other_places:
                applied_filters = {
                    "version": 3
                    if explicit_beer_brand_keys
                    else (2 if include_other_places else 1),
                    "match": "all",
                    "amenities": amenity_keys,
                    "beer_brand": beer_brand_keys[0] if len(beer_brand_keys) == 1 else None,
                }
                if explicit_beer_brand_keys:
                    applied_filters["beer_brands"] = beer_brand_keys
                    applied_filters["beer_match"] = "any"
                if beer_name:
                    applied_filters["beer_name"] = beer_name
                if beer_kind:
                    applied_filters["beer_kind"] = beer_kind
                if include_other_places:
                    applied_filters["include_other_places"] = True
                body["applied_filters"] = applied_filters
            return body

        user_added_items = _nearby_user_added_pub_items(data["lat"], data["lng"], radius_km)
        community_items = (
            _nearby_pub_community_items(
                lat=data["lat"],
                lng=data["lng"],
                radius_km=radius_km,
            )
            if not beer_brand_key and not beer_name and not beer_kind and not amenity_keys
            else []
        )
        beer_brand_items: list[dict] = []
        beer_brand_cache_keys: set[str] = set()
        # Menu-name and beer-kind filters share the brand-filter path: the same
        # AND with amenities and the same empty result.
        beer_filter = bool(beer_brand_keys or beer_name or beer_kind)

        def filter_by_beer_signals(items: list[dict]) -> list[dict]:
            # A menu match must also match the pub name: two venues can share
            # one geohash cell and only one of them pours the beer.
            if beer_name or beer_kind:
                return _filter_items_by_amenity_signals(items, beer_brand_items)
            return _filter_items_by_cache_key(items, beer_brand_cache_keys)

        if beer_filter:
            if beer_name:
                beer_brand_items, beer_brand_cache_keys = _nearby_pub_beer_name_items(
                    beer_name=beer_name,
                    lat=data["lat"],
                    lng=data["lng"],
                    radius_km=radius_km,
                )
            elif beer_kind:
                beer_brand_items, beer_brand_cache_keys = _nearby_pub_beer_kind_items(
                    beer_kind=beer_kind,
                    lat=data["lat"],
                    lng=data["lng"],
                    radius_km=radius_km,
                )
            else:
                beer_brand_items, beer_brand_cache_keys = _nearby_pub_beer_brand_items(
                    brand_keys=beer_brand_keys,
                    lat=data["lat"],
                    lng=data["lng"],
                    radius_km=radius_km,
                )
            user_added_items = filter_by_beer_signals(user_added_items)
            if not beer_brand_cache_keys:
                return Response(
                    response_body(
                        items=[],
                        fetched_at=dj_timezone.now().isoformat(),
                    ),
                    status=status.HTTP_200_OK,
                )

        amenity_items: list[dict] = []
        amenity_cache_keys: set[str] = set()
        if amenity_keys:
            amenity_items, amenity_cache_keys = _nearby_pub_amenity_items(
                amenity_keys=amenity_keys,
                lat=data["lat"],
                lng=data["lng"],
                radius_km=radius_km,
            )
            user_added_items = _filter_items_by_amenity_signals(user_added_items, amenity_items)
            if beer_filter:
                beer_brand_items = _filter_items_by_amenity_signals(beer_brand_items, amenity_items)
                beer_brand_cache_keys = {_item_cache_key(item) for item in beer_brand_items}
                beer_brand_cache_keys.discard("")
            if not amenity_cache_keys or (beer_filter and not beer_brand_cache_keys):
                return Response(
                    response_body(
                        items=[],
                        fetched_at=dj_timezone.now().isoformat(),
                    ),
                    status=status.HTTP_200_OK,
                )

        def apply_filters(items: list[dict]) -> list[dict]:
            filtered_items = items
            if amenity_keys:
                filtered_items = _filter_items_by_amenity_signals(filtered_items, amenity_items)
            if beer_filter:
                filtered_items = filter_by_beer_signals(filtered_items)
                filtered_items = _with_pub_signal_items(beer_brand_items, filtered_items)
                return _with_user_added_items(user_added_items, filtered_items)
            if amenity_keys:
                filtered_items = _with_pub_signal_items(amenity_items, filtered_items)
                return _with_user_added_items(user_added_items, filtered_items)
            existing_items = _with_user_added_items(user_added_items, filtered_items)
            return _with_missing_pub_signal_items(community_items, existing_items)

        def final_items(items: list[dict]) -> list[dict]:
            return _with_pub_name_corrections(_with_canonical_pub_aliases(apply_filters(items)))

        if coverage_country(data["lat"], data["lng"]):
            directory_items = _nearby_pub_directory_items(
                data["lat"],
                data["lng"],
                radius_km,
                int(getattr(settings, "PUBS_NEAR_LOCAL_MAX_ITEMS", 300)),
                include_other_places=include_other_places,
            )
            if directory_items:
                return Response(
                    response_body(
                        items=final_items(directory_items),
                        fetched_at=dj_timezone.now().isoformat(),
                    ),
                    status=status.HTTP_200_OK,
                )
            logger.info(
                "pubs-near: no local directory hits in covered area/%gkm — using local fallbacks",
                radius_km,
            )

        # Quantize to a small shared cache cell but run the search from the user's
        # actual position. The old geohash-5 centre search could be >2 km away at
        # a cell edge, which made dense-city results point to the wrong quarter.
        cache_key = geohash6(data["lat"], data["lng"])
        radius_bucket = _radius_bucket(radius_km)

        row = PubSearchCache.objects.filter(
            cache_key=cache_key, radius_bucket=radius_bucket
        ).first()

        # Existing rows are now immutable local seed data. Serve them regardless
        # of age; refreshing them would spend Mapy credits outside add-pub.
        if row is not None:
            return Response(
                response_body(
                    items=final_items(row.items),
                    fetched_at=row.fetched_at.isoformat(),
                ),
                status=status.HTTP_200_OK,
            )

        # Always return 200 so released clients do not activate their direct
        # Mapy fallback. final_items([]) still contributes nearby community pubs
        # and signal-backed filter results.
        now = dj_timezone.now()
        return Response(
            response_body(
                items=final_items([]),
                fetched_at=now.isoformat(),
            ),
            status=status.HTTP_200_OK,
        )


class _PubLocationLookupBaseView(APIView):
    """Local-first compatibility lookup for the released v1 wire shape."""

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pub_location_lookup"

    max_items = 8

    @staticmethod
    def _local_items(
        query: str,
        lat: float | None,
        lng: float | None,
        limit: int,
        *,
        pub_search: bool = False,
    ) -> list[dict]:
        rows_query = PubDirectory.objects.filter(active=True).exclude(
            venue_kind=PubHours.VenueKind.NOT_PUB
        )
        if pub_search:
            # Community additions are already visible in /pubs/near. Include
            # them in explicit pub search without changing address lookups.
            community_query = UserAddedPub.objects.filter(active=True).exclude(
                cache_key__in=PubHours.objects.filter(
                    venue_kind=PubHours.VenueKind.NOT_PUB
                ).values("cache_key")
            )
            # Search every token across the two catalogue fields, so both
            # "U Jelena Brno" and "U Jelena, Brno" retain the city constraint.
            tokens = query.replace(",", " ").split()
            if not tokens:
                return []
            for token in tokens:
                match = Q(name__icontains=token) | Q(city__icontains=token)
                rows_query = rows_query.filter(match)
                community_query = community_query.filter(match)
        else:
            # Preserve the released add-pub "name, address, city" contract.
            name_query = query.split(",", 1)[0].strip()
            if len(name_query) < 2:
                return []
            rows_query = rows_query.filter(name__icontains=name_query)
        scan_limit = max(limit, int(getattr(settings, "GOOGLE_MAPS_LOCAL_SCAN_LIMIT", 80)))
        rows = list(
            rows_query.only(
                "id",
                "name",
                "lat",
                "lng",
                "cache_key",
                "city",
                "country",
                "venue_kind",
                "discovery_kind",
            )[:scan_limit]
        )
        if pub_search:
            rows.extend(community_query.only(
                "id", "name", "lat", "lng", "cache_key", "city", "address",
            )[:scan_limit])
            blocked = _globally_reported_pub_cache_keys({row.cache_key for row in rows})
            rows = [row for row in rows if row.cache_key not in blocked]
        if lat is not None and lng is not None:
            rows.sort(key=lambda row: _haversine_km(lat, lng, row.lat, row.lng))
        else:
            rows.sort(key=lambda row: (row.name.casefold(), row.pk))

        items = []
        seen = set()
        for row in rows:
            if isinstance(row, UserAddedPub):
                item = _user_added_pub_item(row)
                item["id"] = f"community:{row.pk}"
            else:
                item = _pub_directory_item(row)
                item["id"] = f"local:{row.pk}"
            item["provider"] = "local"
            key = _pub_near_dedupe_key(item)
            if pub_search and key in seen:
                continue
            seen.add(key)
            items.append(item)
            if len(items) >= limit:
                break
        return items

    def _handle(self, payload) -> Response:
        serializer = PubLocationLookupQuerySerializer(data=payload)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        return self._lookup_response(serializer.validated_data)

    def get(self, request: Request) -> Response:
        return self._handle(request.query_params)

    def post(self, request: Request) -> Response:
        # POST keeps addresses and free-form lookup text out of normal access-log
        # request targets. GET remains available for released mobile clients.
        return self._handle(request.data)


class PubLocationSuggestView(_PubLocationLookupBaseView):
    """Local-first autocomplete with a capped Google Places fallback."""

    def _lookup_response(self, data: dict) -> Response:
        # Keep a few local results, but leave room for a missing place that has
        # not made it into the reviewed directory yet. This screen exists
        # specifically for filling those catalogue gaps.
        local_limit = min(4, self.max_items)
        local_items = self._local_items(
            data["query"],
            data.get("lat"),
            data.get("lng"),
            local_limit,
            pub_search=data["pub_search"],
        )
        api_key = getattr(settings, "GOOGLE_MAPS_SERVER_API_KEY", "") or ""
        if not api_key or len(data["query"].strip()) < 3:
            return Response({"items": local_items}, status=status.HTTP_200_OK)

        daily_cap = int(getattr(settings, "GOOGLE_MAPS_DAILY_CAP", 250))
        try:
            with GooglePlacesAutocompleteSource(
                api_key=api_key,
                timeout=int(getattr(settings, "GOOGLE_MAPS_TIMEOUT", 8)),
                reserve_request=lambda: reserve_external_api_request(
                    provider="google_maps",
                    operation="billable",
                    cap=daily_cap,
                ),
            ) as source:
                predictions = source.autocomplete(
                    query=data["query"],
                    lat=data.get("lat"),
                    lng=data.get("lng"),
                    limit=max(0, self.max_items - len(local_items)),
                )
        except GooglePlacesUnavailableError as exc:
            logger.warning(
                "pubs-suggest: Google Places unavailable: %s: %s",
                type(exc).__name__,
                exc,
            )
            return Response({"items": local_items}, status=status.HTTP_200_OK)
        except Exception:
            # The Google leg is a fallback on top of the local directory. An
            # unexpected failure there (budget row, DNS, library error) must
            # degrade to local results, never 500 the whole autocomplete.
            logger.exception("pubs-suggest: Google Places fallback failed")
            return Response({"items": local_items}, status=status.HTTP_200_OK)

        seen_names = {
            normalize_pub_name(str(item.get("name") or ""))
            for item in local_items
        }
        google_items = []
        for prediction in predictions:
            if data["pub_search"] and not {"pub", "bar", "restaurant"}.intersection(prediction.types):
                continue
            name_key = normalize_pub_name(prediction.name)
            if name_key in seen_names:
                continue
            seen_names.add(name_key)
            google_items.append(
                {
                    "id": f"google:{prediction.place_id}",
                    "provider": "google",
                    "providerPlaceId": prediction.place_id,
                    "name": prediction.name,
                    "label": "Google Maps",
                    "location": prediction.location,
                    "type": "poi",
                    **({"types": list(prediction.types)} if data["pub_search"] else {}),
                }
            )
        return Response(
            {"items": [*local_items, *google_items][: self.max_items]},
            status=status.HTTP_200_OK,
        )


class PubLocationGeocodeView(_PubLocationLookupBaseView):
    """Local-first geocode with one explicit Google fallback on a miss."""

    max_items = 3

    def _lookup_response(self, data: dict) -> Response:
        # Address lookup must not return a similarly named pub or a place-id
        # result that bypasses the provider's rooftop precision requirement.
        address_lookup = data["address_lookup"]
        place_id = "" if address_lookup else data.get("place_id") or ""
        if not place_id and not address_lookup:
            local_items = self._local_items(
                data["query"],
                data.get("lat"),
                data.get("lng"),
                self.max_items,
                pub_search=data["pub_search"],
            )
            if local_items:
                return Response({"items": local_items}, status=status.HTTP_200_OK)

        api_key = getattr(settings, "GOOGLE_MAPS_SERVER_API_KEY", "") or ""
        if not api_key:
            return Response(
                {"detail": "Location lookup is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        daily_cap = int(getattr(settings, "GOOGLE_MAPS_DAILY_CAP", 250))
        try:
            with GoogleGeocodingSource(
                api_key=api_key,
                timeout=int(getattr(settings, "GOOGLE_MAPS_TIMEOUT", 8)),
                reserve_request=lambda: reserve_external_api_request(
                    provider="google_maps",
                    operation="billable",
                    cap=daily_cap,
                ),
            ) as source:
                candidate = (
                    source.geocode_place_id(place_id)
                    if place_id
                    else source.geocode_address(address=data["query"], city="")
                )
        except GoogleGeocodingUnavailableError as exc:
            logger.warning(
                "pubs-geocode: Google lookup unavailable: %s: %s",
                type(exc).__name__,
                exc,
            )
            return Response(
                {"detail": "Location lookup is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception:
            logger.exception("pubs-geocode: Google lookup failed")
            return Response(
                {"detail": "Location lookup is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if candidate is None:
            return Response({"items": []}, status=status.HTTP_200_OK)

        if data["pub_search"] and _globally_reported_pub_cache_keys(
            {geohash8(candidate.lat, candidate.lng)}
        ):
            return Response({"items": []}, status=status.HTTP_200_OK)

        regional_structure = []
        if candidate.city:
            regional_structure.append({"name": candidate.city, "type": "regional.municipality"})
        if candidate.address:
            regional_structure.append({"name": candidate.address, "type": "regional.street"})
        item = {
            "id": f"google:{candidate.place_id}" if candidate.place_id else "google:geocode",
            "provider": "google",
            "providerPlaceId": candidate.place_id,
            "name": data["query"].split(",", 1)[0].strip(),
            "label": "Adresa",
            "position": {"lat": candidate.lat, "lon": candidate.lng},
            "type": "regional.address",
            "regionalStructure": regional_structure,
            "attributions": ["Google Maps"],
            **({"precise": True} if address_lookup else {}),
        }
        return Response({"items": [item]}, status=status.HTTP_200_OK)


class PubLocationReverseGeocodeView(APIView):
    """Resolve one user-confirmed map point to editable city/address fields."""

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pub_location_lookup"

    def post(self, request: Request) -> Response:
        serializer = PubLocationReverseGeocodeSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data

        api_key = getattr(settings, "GOOGLE_MAPS_SERVER_API_KEY", "") or ""
        if not api_key:
            return Response(
                {"detail": "Location lookup is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        daily_cap = int(getattr(settings, "GOOGLE_MAPS_DAILY_CAP", 250))
        try:
            with GoogleGeocodingSource(
                api_key=api_key,
                timeout=int(getattr(settings, "GOOGLE_MAPS_TIMEOUT", 8)),
                reserve_request=lambda: reserve_external_api_request(
                    provider="google_maps",
                    operation="billable",
                    cap=daily_cap,
                ),
            ) as source:
                candidate = source.reverse_geocode(
                    lat=data["lat"], lng=data["lng"], require_precise=data["require_precise"],
                )
        except GoogleGeocodingUnavailableError as exc:
            logger.warning(
                "pubs-reverse-geocode: Google lookup unavailable: %s: %s",
                type(exc).__name__,
                exc,
            )
            return Response(
                {"detail": "Location lookup is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception:
            logger.exception("pubs-reverse-geocode: Google lookup failed")
            return Response(
                {"detail": "Location lookup is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if candidate is None:
            return Response({"items": []}, status=status.HTTP_200_OK)

        regional_structure = []
        if candidate.city:
            regional_structure.append(
                {"name": candidate.city, "type": "regional.municipality"}
            )
        if candidate.address:
            regional_structure.append(
                {"name": candidate.address, "type": "regional.street"}
            )
        return Response(
            {
                "items": [
                    {
                        "id": (
                            f"google:{candidate.place_id}"
                            if candidate.place_id
                            else "google:reverse-geocode"
                        ),
                        "provider": "google",
                        "providerPlaceId": candidate.place_id,
                        "name": candidate.address or candidate.city or gettext("Vybraný bod"),
                        # Category enum, same contract as the directory "label".
                        "label": "Adresa",
                        "position": {"lat": candidate.lat, "lon": candidate.lng},
                        "type": "regional.address",
                        "regionalStructure": regional_structure,
                        "attributions": ["Google Maps"],
                        **({"precise": True} if data["require_precise"] else {}),
                    }
                ]
            },
            status=status.HTTP_200_OK,
        )


class ReleaseNotesView(APIView):
    """
    GET /v1/release-notes              → full published changelog (newest first)
    GET /v1/release-notes?version=<v>  → the published note for that version, 404 if none

    Two read shapes on one endpoint, both unauthenticated:

    - With ``version``: the launch popup's single-note lookup. The app calls this
      right after an update; a 404 (no note for this version) is an expected,
      cheap miss, not an error.
    - Without ``version``: the collection, used by the in-app "O appce" screen to
      let the user scroll through every update. Returns ``{"notes": [...]}``
      ordered newest-first (ReleaseNote.Meta.ordering = ["-created_at"]).
    """

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_reads"

    def get(self, request: Request) -> Response:
        version = (request.query_params.get("version") or "").strip()

        # No version → the whole published changelog for the "O appce" screen.
        if not version:
            notes = ReleaseNote.objects.filter(is_published=True).prefetch_related("items")
            try:
                notes, page = _optional_snapshot_page(request, notes, max_limit=100)
            except ValueError:
                return Response(
                    {"detail": "Invalid pagination."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(
                {"notes": ReleaseNoteSerializer(notes, many=True).data, **page},
                status=status.HTTP_200_OK,
            )

        note = (
            ReleaseNote.objects.filter(version=version, is_published=True)
            .prefetch_related("items")
            .first()
        )
        if note is None:
            logger.info("release note missing: no published note for version %r", version[:32])
            return Response(
                {"detail": "No release note for this version."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(ReleaseNoteSerializer(note).data, status=status.HTTP_200_OK)


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _load_export_account(account: Account) -> Account:
    """Load the account plus every relation serialized by the export endpoint.

    Relations that are usually empty (tombstones, ledgers, follows, photo
    contest rows) are checked with cheap ``Exists`` annotations inside the
    single Account SELECT and only prefetched when non-empty; when empty the
    prefetch cache is seeded with ``[]`` so serialization performs zero query.
    """

    loaded_account = (
        Account.objects.select_related("email_credential", "usage_stats")
        .annotate(
            has_tours=Exists(TourPlan.objects.filter(owner=OuterRef("pk"), deleted_at__isnull=True)),
            has_tour_runs=Exists(TourRunMember.objects.filter(account=OuterRef("pk"))),
            has_tour_invites=Exists(TourInvite.objects.filter(invitee=OuterRef("pk"))),
            has_amenity_vote_tombstones=Exists(
                PubAmenityVoteTombstone.objects.filter(account=OuterRef("pk"))
            ),
            has_pub_rating_tombstones=Exists(
                PubRatingTombstone.objects.filter(account=OuterRef("pk"))
            ),
            has_pub_favorite_tombstones=Exists(
                PubFavoriteTombstone.objects.filter(account=OuterRef("pk"))
            ),
            has_pub_visited_marks=Exists(PubVisitedMark.objects.filter(account=OuterRef("pk"))),
            has_pub_visited_mark_tombstones=Exists(
                PubVisitedMarkTombstone.objects.filter(account=OuterRef("pk"))
            ),
            has_amenity_xp_ledger=Exists(AmenityXpLedger.objects.filter(account=OuterRef("pk"))),
            has_mapped_pubs=Exists(AccountMappedPub.objects.filter(account=OuterRef("pk"))),
            has_pub_completions=Exists(AccountPubCompletion.objects.filter(account=OuterRef("pk"))),
            has_community_xp_ledger=Exists(
                PubCommunityXpLedger.objects.filter(account=OuterRef("pk"))
            ),
            has_pub_name_corrections=Exists(
                PubNameCorrection.objects.filter(account=OuterRef("pk"))
            ),
            has_added_pubs=Exists(UserAddedPub.objects.filter(account=OuterRef("pk"))),
            has_following_set=Exists(Follow.objects.filter(follower=OuterRef("pk"))),
            has_follower_set=Exists(Follow.objects.filter(target=OuterRef("pk"))),
            has_photo_contest_entries=Exists(
                PhotoContestEntry.objects.filter(account=OuterRef("pk"))
            ),
            has_photo_contest_votes=Exists(PhotoContestVote.objects.filter(voter=OuterRef("pk"))),
            has_community_data=Exists(PubCommunityData.objects.filter(account=OuterRef("pk"))),
            has_pub_beer_brands=Exists(PubBeerBrand.objects.filter(account=OuterRef("pk"))),
            has_pub_beer_products=Exists(PubBeerProduct.objects.filter(account=OuterRef("pk"))),
            has_auth_tokens=Exists(AuthToken.objects.filter(account=OuterRef("pk"))),
            has_identity_aliases=Exists(
                AccountIdentityAlias.objects.filter(account=OuterRef("pk"))
            ),
            has_targeted_friend_activities=Exists(
                FriendPubActivityRecipient.objects.filter(account=OuterRef("pk"))
            ),
            has_beer_photo_deletion_tombstones=Exists(
                BeerPhotoDeletionTombstone.objects.filter(account=OuterRef("pk"))
            ),
            has_beer_watches=Exists(BeerWatch.objects.filter(account=OuterRef("pk"))),
            has_beer_watch_pushes=Exists(BeerWatchPush.objects.filter(account=OuterRef("pk"))),
            has_beer_tap_events=Exists(BeerTapEvent.objects.filter(contributor=OuterRef("pk"))),
        )
        .prefetch_related(
            "identities",
            "push_devices",
            Prefetch(
                "drinks",
                queryset=DrinkLog.objects.select_related("party_evening"),
            ),
            Prefetch(
                "beer_checkins",
                queryset=BeerCheckIn.objects.order_by("-checked_in_at", "created_at", "id"),
            ),
            Prefetch(
                "beer_checkin_reactions",
                queryset=BeerCheckInReaction.objects.select_related("checkin"),
            ),
            "published_nights",
            Prefetch(
                "night_rounds",
                queryset=NightRound.objects.select_related("night"),
            ),
            Prefetch(
                "published_night_comments",
                queryset=PublishedNightComment.objects.select_related("night").order_by(
                    "created_at", "id"
                ),
            ),
            Prefetch(
                "beer_photos",
                queryset=BeerPhoto.objects.select_related("party_evening").order_by(
                    "-taken_at", "id"
                ),
            ),
            Prefetch(
                "pub_visits",
                queryset=PubVisit.objects.select_related("party_evening"),
            ),
            "pub_ratings",
            "pub_favorites",
            "contribution_logs",
            "pub_reports",
            "feedback_reports",
            Prefetch(
                "client_events",
                queryset=ClientEvent.objects.order_by("-created_at", "id"),
            ),
            "amenity_votes",
            Prefetch(
                "sent_friendships",
                queryset=Friendship.objects.select_related("requester", "recipient"),
            ),
            Prefetch(
                "received_friendships",
                queryset=Friendship.objects.select_related("requester", "recipient"),
            ),
            "friend_pub_activities",
            Prefetch(
                "activity_responses",
                queryset=FriendActivityResponse.objects.select_related("activity"),
            ),
            Prefetch(
                "activity_messages",
                queryset=FriendActivityMessage.objects.select_related("activity"),
            ),
            Prefetch(
                "activity_reactions",
                queryset=FriendActivityReaction.objects.select_related("activity"),
            ),
            Prefetch("visit_reactions", queryset=PubVisitReaction.objects.select_related("visit__account")),
            Prefetch("home_checkins", queryset=FriendHomeCheckin.objects.select_related("activity")),
            Prefetch(
                "friend_notifications",
                queryset=FriendNotification.objects.select_related(
                    "actor", "friendship", "activity"
                ),
            ),
            Prefetch(
                "blocks_made",
                queryset=FriendBlock.objects.select_related("blocked"),
            ),
            "invite_codes",
            Prefetch(
                "content_reports_made",
                queryset=ContentReport.objects.select_related("target_account"),
            ),
            Prefetch(
                "hosted_party_evenings",
                queryset=PartyEvening.objects.order_by("-started_at", "id"),
            ),
            Prefetch(
                "party_evening_memberships",
                queryset=PartyEveningMember.objects.select_related("evening").order_by(
                    "-joined_at", "id"
                ),
            ),
            Prefetch(
                "party_evening_drinks",
                queryset=PartyEveningDrink.objects.select_related("evening").order_by(
                    "shared_at", "id"
                ),
            ),
            Prefetch(
                "started_party_games",
                queryset=PartyGame.objects.select_related("evening").order_by("started_at", "id"),
            ),
            Prefetch(
                "party_game_events",
                queryset=PartyGameEvent.objects.select_related("game__evening", "subject").order_by(
                    "created_at", "id"
                ),
            ),
            Prefetch(
                "party_game_scores",
                queryset=PartyGameEvent.objects.select_related("game__evening").order_by(
                    "created_at", "id"
                ),
            ),
            Prefetch(
                "pub_event_suggestions",
                queryset=PubEvent.objects.order_by("starts_at", "created_at"),
            ),
            Prefetch(
                "hosted_community_events",
                queryset=CommunityEvent.objects.order_by("starts_at", "created_at"),
            ),
            Prefetch(
                "community_event_memberships",
                queryset=CommunityEventMembership.objects.select_related("event").order_by(
                    "requested_at", "id"
                ),
            ),
            Prefetch(
                "created_community_event_teams",
                queryset=CommunityEventTeam.objects.select_related("event").order_by(
                    "created_at", "id"
                ),
            ),
            Prefetch(
                "community_event_team_memberships",
                queryset=CommunityEventTeamMembership.objects.select_related(
                    "event", "team"
                ).order_by("joined_at", "id"),
            ),
        )
        .get(pk=account.pk)
    )

    conditional_prefetches: list[tuple[str, str, Prefetch | None]] = [
        (
            "tours",
            "has_tours",
            Prefetch("tours", queryset=TourPlan.objects.filter(deleted_at__isnull=True).prefetch_related("stops").select_related("publication")),
        ),
        (
            "tour_run_memberships",
            "has_tour_runs",
            Prefetch("tour_run_memberships", queryset=TourRunMember.objects.select_related("run__publication").order_by("joined_at")),
        ),
        (
            "tour_invites",
            "has_tour_invites",
            Prefetch("tour_invites", queryset=TourInvite.objects.select_related("plan").order_by("created_at", "pk")),
        ),
        (
            "amenity_vote_tombstones",
            "has_amenity_vote_tombstones",
            None,
        ),
        ("pub_rating_tombstones", "has_pub_rating_tombstones", None),
        ("pub_favorite_tombstones", "has_pub_favorite_tombstones", None),
        ("pub_visited_marks", "has_pub_visited_marks", None),
        ("pub_visited_mark_tombstones", "has_pub_visited_mark_tombstones", None),
        ("amenity_xp_ledger", "has_amenity_xp_ledger", None),
        ("mapped_pubs", "has_mapped_pubs", None),
        ("pub_completions", "has_pub_completions", None),
        ("community_xp_ledger", "has_community_xp_ledger", None),
        ("pub_name_corrections", "has_pub_name_corrections", None),
        ("added_pubs", "has_added_pubs", None),
        (
            "following_set",
            "has_following_set",
            Prefetch(
                "following_set",
                queryset=Follow.objects.select_related("target").order_by("created_at", "id"),
            ),
        ),
        (
            "follower_set",
            "has_follower_set",
            Prefetch(
                "follower_set",
                queryset=Follow.objects.select_related("follower").order_by("created_at", "id"),
            ),
        ),
        (
            "photo_contest_entries",
            "has_photo_contest_entries",
            Prefetch(
                "photo_contest_entries",
                queryset=PhotoContestEntry.objects.select_related("contest", "photo").order_by(
                    "created_at", "id"
                ),
            ),
        ),
        (
            "photo_contest_votes",
            "has_photo_contest_votes",
            Prefetch(
                "photo_contest_votes",
                queryset=PhotoContestVote.objects.select_related("contest", "entry").order_by(
                    "created_at", "id"
                ),
            ),
        ),
        ("community_data", "has_community_data", None),
        ("pub_beer_brands", "has_pub_beer_brands", None),
        ("pub_beer_products", "has_pub_beer_products", None),
        ("auth_tokens", "has_auth_tokens", None),
        ("identity_aliases", "has_identity_aliases", None),
        (
            "targeted_friend_pub_activities",
            "has_targeted_friend_activities",
            Prefetch(
                "targeted_friend_pub_activities",
                queryset=FriendPubActivityRecipient.objects.select_related("activity"),
            ),
        ),
        (
            "beer_photo_deletion_tombstones",
            "has_beer_photo_deletion_tombstones",
            None,
        ),
        (
            "beer_watches",
            "has_beer_watches",
            Prefetch(
                "beer_watches",
                queryset=BeerWatch.objects.select_related("product").order_by("created_at", "id"),
            ),
        ),
        (
            "beer_watch_pushes",
            "has_beer_watch_pushes",
            Prefetch(
                "beer_watch_pushes",
                queryset=BeerWatchPush.objects.select_related("event__product").order_by(
                    "local_date", "id"
                ),
            ),
        ),
        (
            "beer_tap_events",
            "has_beer_tap_events",
            Prefetch(
                "beer_tap_events",
                queryset=BeerTapEvent.objects.select_related("product")
                .annotate(helped_count=Count("pushes"))
                .order_by("observed_at", "id"),
            ),
        ),
    ]
    for relation_name, flag_name, custom_prefetch in conditional_prefetches:
        if getattr(loaded_account, flag_name):
            prefetch_related_objects(
                [loaded_account],
                custom_prefetch if custom_prefetch is not None else relation_name,
            )
        else:
            loaded_account._prefetched_objects_cache[relation_name] = []

    return loaded_account


def _export_account_identity(account: Account) -> dict:
    credential = getattr(account, "email_credential", None)
    identities = list(account.identities.all())
    social_email = next((identity.email for identity in identities if identity.email), "")
    return {
        "email": credential.email if credential is not None else social_email,
        "email_verified": bool(credential and credential.email_verified),
        "providers": [
            *(["email"] if credential is not None else []),
            *(identity.provider for identity in identities),
        ],
        "identities": [
            {
                "provider": identity.provider,
                "subject": identity.subject,
                "email": identity.email,
                "created_at": _iso(identity.created_at),
            }
            for identity in identities
        ],
    }


def _export_party_game_data(account: Account) -> dict:
    """Export only game rows and event detail that belong to this account.

    Events authored by the account are their user-generated data, so their
    bounded payload is included (quiz answers and locally submitted results
    live there). Events authored by somebody else are included only when the
    account was their score subject, and deliberately omit the other person's
    client id, identity and opaque payload.
    """
    started_games = list(account.started_party_games.all())
    authored_events = list(account.party_game_events.all())
    subject_events = [
        event for event in account.party_game_scores.all() if event.account_id != account.id
    ]

    games_by_id = {game.id: game for game in started_games}
    for event in [*authored_events, *subject_events]:
        games_by_id[event.game_id] = event.game

    return {
        "games": [
            {
                "id": str(game.public_id),
                "client_id": str(game.client_id) if game.started_by_id == account.id else None,
                "evening_id": str(game.evening.public_id),
                "catalog_key": game.catalog_key,
                "name": game.name,
                "scoring": game.scoring,
                "started_by_account": game.started_by_id == account.id,
                "started_at": _iso(game.started_at),
                "ended_at": _iso(game.ended_at),
            }
            for game in sorted(games_by_id.values(), key=lambda row: (row.started_at, row.id))
        ],
        "events_authored": [
            {
                "id": event.id,
                "client_id": str(event.client_id),
                "game_id": str(event.game.public_id),
                "kind": event.kind,
                "subject": (
                    "self"
                    if event.subject_id == account.id
                    else ("other" if event.subject_id is not None else None)
                ),
                "delta": event.delta,
                "payload": event.payload,
                "created_at": _iso(event.created_at),
            }
            for event in authored_events
        ],
        "score_events_as_subject": [
            {
                "id": event.id,
                "game_id": str(event.game.public_id),
                "kind": event.kind,
                "delta": event.delta,
                "created_at": _iso(event.created_at),
            }
            for event in subject_events
        ],
    }


def _export_media_url(field_file) -> str | None:
    """Return a ``PUBLIC_API_ORIGIN``-absolute URL for a stored file, else None."""

    if not field_file:
        return None
    try:
        url = field_file.url
    except ValueError:
        return None
    if not url:
        return None
    if url.startswith(("http://", "https://")):
        return url
    origin = settings.PUBLIC_API_ORIGIN.rstrip("/")
    return f"{origin}/{url.lstrip('/')}"


def _export_account_data(account: Account) -> dict:
    """Return a GDPR-style JSON export for one account, excluding secrets."""

    usage = getattr(account, "usage_stats", None)
    credential = getattr(account, "email_credential", None)
    identity = _export_account_identity(account)
    from pubs.tours import tour_export
    return {
        "tours": [tour_export(plan) for plan in account.tours.all() if plan.deleted_at is None],
        "tour_runs": [
            {"run_id": str(row.run_id), "tour": row.run.publication.title, "joined_at": row.joined_at.isoformat(),
             "left_at": row.left_at.isoformat() if row.left_at else None,
             "completed_at": row.completed_at.isoformat() if row.completed_at else None}
            for row in account.tour_run_memberships.all()
        ],
        # Invites to friends' tours and my answers; the tour itself stays its owner's data.
        "tour_invites": [
            {"tour_id": str(row.plan_id), "tour": row.plan.title, "status": row.status,
             "invited_at": row.created_at.isoformat(),
             "responded_at": row.responded_at.isoformat() if row.responded_at else None}
            for row in account.tour_invites.all()
        ],
        "exported_at": dj_timezone.now().isoformat(),
        "account": {
            "id": str(account.public_id),
            "identity_aliases": [
                {
                    "id": str(alias.public_id),
                    "created_at": _iso(alias.created_at),
                }
                for alias in account.identity_aliases.all()
            ],
            "device_id": account.device_id,
            "nickname": account.nickname,
            "display_name": account.display_name,
            "has_avatar": bool(account.avatar),
            "avatar_url": _export_media_url(account.avatar),
            "is_public": account.is_public,
            "email": identity["email"],
            "email_verified": identity["email_verified"],
            "providers": identity["providers"],
            "identities": identity["identities"],
            "status": account.status,
            "quorum_trusted_at": _iso(account.quorum_trusted_at),
            "created_at": _iso(account.created_at),
            "last_seen_at": _iso(account.last_seen_at),
            "ugc_terms_version": account.ugc_terms_version,
            "ugc_terms_accepted_at": _iso(account.ugc_terms_accepted_at),
        },
        "settings": {
            "hide_pub_names": account.hide_pub_names,
            "compass_mode": account.compass_mode,
            "max_distance_km": account.max_distance_km,
            "price_currency": account.price_currency,
            "haptic_enabled": account.haptic_enabled,
            "sound_enabled": account.sound_enabled,
            "hide_closed_pubs": account.hide_closed_pubs,
            "marketing_emails_enabled": account.marketing_emails_enabled,
            "ghost_mode": account.ghost_mode,
            "share_drinks_with_parta": account.share_drinks_with_parta,
            "table_visible_until": _iso(account.table_visible_until),
            "quiet_hours_enabled": account.quiet_hours_enabled,
            "quiet_hours_start": account.quiet_hours_start,
            "quiet_hours_end": account.quiet_hours_end,
            "excluded_from_leaderboards": account.excluded_from_leaderboards,
            "share_default": account.share_default,
            "night_autopublish": account.night_autopublish,
            "show_as_pub_regular": account.show_as_pub_regular,
        },
        "auth_sessions": [
            {
                "kind": row.kind,
                "device_label": row.device_label,
                "created_at": _iso(row.created_at),
                "last_used_at": _iso(row.last_used_at),
                "expires_at": _iso(row.expires_at),
            }
            for row in account.auth_tokens.all()
        ],
        "email_credential": (
            {
                "created_at": _iso(credential.created_at),
                "updated_at": _iso(credential.updated_at),
            }
            if credential is not None
            else None
        ),
        "offline_mutation_tombstones": [
            {
                "resource": row.resource,
                "client_id": str(row.client_id),
                "deleted_at": _iso(row.deleted_at),
                "client_updated_at": _iso(row.client_updated_at),
            }
            for row in account.offline_mutation_tombstones.all()
        ],
        "beer_photo_deletion_tombstones": [
            {
                "client_id": str(row.client_id),
                "created_at": _iso(row.created_at),
            }
            for row in account.beer_photo_deletion_tombstones.all()
        ],
        "subscription": {
            "tier": account.subscription_tier,
            "status": account.subscription_status,
            "platform": account.subscription_platform,
            "product_id": account.subscription_product_id,
            "original_transaction_id": account.subscription_original_transaction_id,
            "expires_at": _iso(account.subscription_expires_at),
            "updated_at": _iso(account.subscription_updated_at),
        },
        "push_devices": [
            {
                "platform": device.platform,
                "permission_status": device.permission_status,
                "enabled": device.enabled,
                "app_version": device.app_version,
                "created_at": _iso(device.created_at),
                "updated_at": _iso(device.updated_at),
                "last_registered_at": _iso(device.last_registered_at),
            }
            for device in account.push_devices.all()
        ],
        "beer_watch": {
            "radius_m": account.beer_watch_radius_m,
            # Only the ~500 m grid cell the app sent, never a precise position.
            "location": (
                {"lat": account.beer_watch_lat, "lng": account.beer_watch_lng}
                if account.beer_watch_lat is not None
                else None
            ),
            "located_at": _iso(account.beer_watch_located_at),
            "watches": [
                {
                    "product_key": watch.product.key,
                    "name": watch.product.name,
                    "created_at": _iso(watch.created_at),
                }
                for watch in account.beer_watches.all()
            ],
            "pushes": [
                {
                    "local_date": push.local_date.isoformat(),
                    "sent_at": _iso(push.sent_at),
                    "product_key": push.event.product.key,
                    "pub_name": push.event.pub_name,
                }
                for push in account.beer_watch_pushes.all()
            ],
            "contributed_events": [
                {
                    "cache_key": event.cache_key,
                    "pub_name": event.pub_name,
                    "product_key": event.product.key,
                    "observed_at": _iso(event.observed_at),
                    "helped_count": event.helped_count,
                }
                for event in account.beer_tap_events.all()
            ],
        },
        "usage": {
            "app_open_count": usage.app_open_count if usage else 0,
            "app_foreground_count": usage.app_foreground_count if usage else 0,
            "walked_distance_m": usage.walked_distance_m if usage else 0,
            "client_warning_count": usage.client_warning_count if usage else 0,
            "client_error_count": usage.client_error_count if usage else 0,
            "api_failure_count": usage.api_failure_count if usage else 0,
            "mapper_xp": usage.mapper_xp if usage else 0,
            "pivar_xp": usage.pivar_xp if usage else 0,
            "mapped_pubs_count": usage.mapped_pubs_count if usage else 0,
            "first_mapper_count": usage.first_mapper_count if usage else 0,
            "amenity_votes_count": usage.amenity_votes_count if usage else 0,
            "completed_pubs_count": usage.completed_pubs_count if usage else 0,
            "photo_contest_wins_count": usage.photo_contest_wins_count if usage else 0,
            "last_app_open_at": _iso(usage.last_app_open_at) if usage else None,
            "last_event_at": _iso(usage.last_event_at) if usage else None,
            "last_app_version": usage.last_app_version if usage else "",
            "last_platform": usage.last_platform if usage else "",
            "last_os_version": usage.last_os_version if usage else "",
        },
        "beer_style_votes": [
            {
                "beer": vote.product.name,
                "style": vote.style,
                "updated_at": _iso(vote.updated_at),
            }
            for vote in account.beer_style_votes.select_related("product").order_by("-updated_at")
        ],
        "xp_events": [
            {
                "reason": event.reason,
                "amount": event.amount,
                "cache_key": event.cache_key,
                "pub_name": event.pub_name,
                "created_at": _iso(event.created_at),
            }
            for event in account.xp_events.order_by("-created_at")
        ],
        "telemetry_events": [
            {
                "event": event.event,
                "severity": event.severity,
                "message": event.message,
                "context": event.context,
                "app_version": event.app_version,
                "platform": event.platform,
                "os_version": event.os_version,
                "created_at": _iso(event.created_at),
            }
            for event in account.client_events.all()
        ],
        "drinks": [
            {
                "client_id": str(drink.client_id),
                "cache_key": drink.cache_key,
                "name": drink.name,
                "lat": drink.lat,
                "lng": drink.lng,
                "city": drink.city,
                "external_id": drink.external_id,
                "drink_type": drink.drink_type,
                "place_context": drink.place_context,
                "serving_type": drink.serving_type,
                "beer_name": drink.beer_name,
                "price_czk": drink.price_czk,
                "volume_ml": drink.volume_ml,
                "is_suspect": drink.is_suspect,
                "suspect_reason": drink.suspect_reason,
                "beer_brand_key": drink.beer_brand_key,
                "beer_brand_name": drink.beer_brand_name,
                "beer_product_key": drink.beer_product_key,
                "beer_product_name": drink.beer_product_name,
                "party_evening_id": (
                    str(drink.party_evening.public_id) if drink.party_evening_id else None
                ),
                "drank_at": _iso(drink.drank_at),
                "created_at": _iso(drink.created_at),
            }
            for drink in account.drinks.all()
        ],
        "beer_checkins": [
            {
                "id": str(checkin.public_id),
                "client_id": str(checkin.client_id),
                "beer_name": checkin.beer_name,
                "beer_key": checkin.beer_key,
                "brewery_key": checkin.brewery_key,
                "brewery_name": checkin.brewery_name,
                "beer_style": checkin.beer_style,
                "abv": str(checkin.abv) if checkin.abv is not None else None,
                "quantity": checkin.quantity,
                "price_czk": checkin.price_czk,
                "rating": str(checkin.rating) if checkin.rating is not None else None,
                "tags": normalize_beer_checkin_tags(checkin.tags),
                "note": checkin.note,
                "pub_cache_key": checkin.pub_cache_key,
                "pub_name": checkin.pub_name,
                "pub_city": checkin.pub_city,
                "visit_client_id": (
                    str(checkin.visit_client_id) if checkin.visit_client_id else None
                ),
                "visibility": checkin.visibility,
                "checked_in_at": _iso(checkin.checked_in_at),
                "ended_at": _iso(checkin.ended_at),
                "created_at": _iso(checkin.created_at),
                "updated_at": _iso(checkin.updated_at),
            }
            for checkin in account.beer_checkins.all()
        ],
        "beer_photos": [
            {
                "id": str(photo.public_id),
                "client_id": str(photo.client_id),
                "image_url": _export_media_url(photo.image),
                "caption": photo.caption,
                "pub_cache_key": photo.pub_cache_key or None,
                "pub_name": photo.pub_name or None,
                "pub_city": photo.pub_city or None,
                "beer_name": photo.beer_name or None,
                "visibility": photo.visibility,
                "taken_at": _iso(photo.taken_at),
                "created_at": _iso(photo.created_at),
                "party_evening_id": (
                    str(photo.party_evening.public_id) if photo.party_evening_id else None
                ),
            }
            for photo in account.beer_photos.all()
        ],
        "published_nights": [
            {
                "id": str(night.public_id),
                "client_id": str(night.client_id),
                "client_aliases": list(night.client_aliases or []),
                "drinking_day": night.drinking_day.isoformat(),
                "started_at": _iso(night.started_at),
                "ended_at": _iso(night.ended_at),
                "beer_count": night.beer_count,
                "wine_count": night.wine_count,
                "soft_drink_count": night.soft_drink_count,
                "shot_count": night.shot_count,
                "pub_names": night.pub_names,
                "city": night.city,
                "duration_minutes": night.duration_minutes,
                "title": night.title,
                "roast_line": night.roast_line,
                "roast_basis": night.roast_basis,
                "participant_ids": list(night.participant_ids or []),
                "photo_ids": list(night.photo_ids or []),
                "hide_photos": night.hide_photos,
                "game_ids": list(night.game_ids or []),
                "visibility": night.visibility,
                "is_removed": night.is_removed,
                "created_at": _iso(night.created_at),
                "updated_at": _iso(night.updated_at),
            }
            for night in account.published_nights.all()
        ],
        "published_night_comments": [
            {
                "id": str(comment.public_id),
                "client_id": str(comment.client_id),
                "night_id": str(comment.night.public_id),
                "body": comment.body,
                "is_removed": comment.is_removed,
                "created_at": _iso(comment.created_at),
                "updated_at": _iso(comment.updated_at),
            }
            for comment in account.published_night_comments.all()
        ],
        "social": {
            "following": [str(row.target.public_id) for row in account.following_set.all()],
            "followers": [str(row.follower.public_id) for row in account.follower_set.all()],
            "friendships": [
                {
                    "id": str(row.public_id),
                    "status": row.status,
                    "requester_id": str(row.requester.public_id),
                    "recipient_id": str(row.recipient.public_id),
                    "requested_at": _iso(row.requested_at),
                    "responded_at": _iso(row.responded_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in [*account.sent_friendships.all(), *account.received_friendships.all()]
            ],
            "friend_activities": [
                {
                    "id": str(activity.public_id),
                    "client_id": str(activity.client_id),
                    "cache_key": activity.cache_key,
                    "name": activity.name,
                    "city": activity.city,
                    "external_id": activity.external_id,
                    "message": activity.message,
                    "kind": activity.kind,
                    "place_kind": activity.place_kind,
                    "address": activity.address,
                    "scheduled_for": _iso(activity.scheduled_for),
                    "reminder_sent_at": _iso(activity.reminder_sent_at),
                    "started_at": _iso(activity.started_at),
                    "expires_at": _iso(activity.expires_at),
                    "active": activity.active,
                    "created_at": _iso(activity.created_at),
                    "updated_at": _iso(activity.updated_at),
                }
                for activity in account.friend_pub_activities.all()
            ],
            "targeted_friend_activities": [
                {
                    "activity_id": str(row.activity.public_id),
                    "created_at": _iso(row.created_at),
                }
                for row in account.targeted_friend_pub_activities.all()
            ],
            "rsvp": [
                {
                    "activity_id": str(row.activity.public_id),
                    "response": row.response,
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.activity_responses.all()
            ],
            "messages": [
                {
                    "id": str(row.public_id),
                    "activity_id": str(row.activity.public_id),
                    "body": row.body,
                    "removed": row.is_removed,
                    "created_at": _iso(row.created_at),
                }
                for row in account.activity_messages.all()
            ],
            "home_checkins": [
                {
                    "activity_id": str(row.activity.public_id),
                    "joined_at": _iso(row.joined_at),
                    "left_at": _iso(row.left_at),
                }
                for row in account.home_checkins.all()
            ],
            "reactions": [
                {
                    "target": "friend_activity",
                    "activity_id": str(row.activity.public_id),
                    "kind": row.kind,
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.activity_reactions.all()
            ]
            + [
                {
                    "target": "beer_checkin",
                    "checkin_id": str(row.checkin.public_id),
                    "kind": row.kind,
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.beer_checkin_reactions.all()
            ]
            + [
                {
                    "target": "published_night",
                    "night_id": str(row.night.public_id),
                    "kind": "round",
                    "created_at": _iso(row.created_at),
                }
                for row in account.night_rounds.all()
            ]
            + [
                {
                    "target": "friend_presence",
                    "friend_id": str(row.visit.account.public_id),
                    "pub_name": row.visit.name,
                    "kind": row.kind,
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.visit_reactions.all()
            ],
            "notifications": [
                {
                    "id": str(row.public_id),
                    "kind": row.kind,
                    "title": row.title,
                    "body": row.body,
                    "actor_id": str(row.actor.public_id) if row.actor_id else None,
                    "friendship_id": (str(row.friendship.public_id) if row.friendship_id else None),
                    "activity_id": str(row.activity.public_id) if row.activity_id else None,
                    "pub_cache_key": row.pub_cache_key,
                    "pub_name": row.pub_name,
                    "read_at": _iso(row.read_at),
                    "created_at": _iso(row.created_at),
                }
                for row in account.friend_notifications.all()
            ],
            "blocks": [
                {
                    "direction": "made",
                    "account_id": str(row.blocked.public_id),
                    "created_at": _iso(row.created_at),
                }
                for row in account.blocks_made.all()
            ],
            "invite_codes": [
                {
                    "created_at": _iso(row.created_at),
                    "expires_at": _iso(row.expires_at),
                    "revoked": row.revoked,
                }
                for row in account.invite_codes.all()
            ],
        },
        "party_evenings": {
            "hosted": [
                {
                    "id": str(evening.public_id),
                    "client_id": str(evening.client_id),
                    "pub_name": evening.pub_name,
                    "pub_city": evening.pub_city,
                    "active": evening.active,
                    "started_at": _iso(evening.started_at),
                    "ended_at": _iso(evening.ended_at),
                    "created_at": _iso(evening.created_at),
                    "updated_at": _iso(evening.updated_at),
                }
                for evening in account.hosted_party_evenings.all()
            ],
            "memberships": [
                {
                    "evening_id": str(membership.evening.public_id),
                    "active": membership.active,
                    "joined_at": _iso(membership.joined_at),
                    "left_at": _iso(membership.left_at),
                }
                for membership in account.party_evening_memberships.all()
            ],
            "drinks": [
                {
                    "evening_id": str(drink.evening.public_id),
                    "client_id": str(drink.client_id),
                    "beer_name": drink.beer_name,
                    "quantity": drink.quantity,
                    "shared_at": _iso(drink.shared_at),
                }
                for drink in account.party_evening_drinks.all()
            ],
        },
        "party_games": _export_party_game_data(account),
        "pub_event_suggestions": [
            {
                "id": str(event.id),
                "client_id": str(event.client_id),
                "cache_key": event.cache_key,
                "name": event.name,
                "lat": event.lat,
                "lng": event.lng,
                "city": event.city,
                "external_id": event.external_id,
                "title": event.title,
                "details": event.details,
                "starts_at": _iso(event.starts_at),
                "ends_at": _iso(event.ends_at),
                "status": event.status,
                "verified_at": _iso(event.verified_at),
                "created_at": _iso(event.created_at),
                "updated_at": _iso(event.updated_at),
            }
            for event in account.pub_event_suggestions.all()
        ],
        "community_events": {
            "hosted": [
                {
                    "id": str(event.id),
                    "client_id": str(event.client_id),
                    "title": event.title,
                    "description": event.description,
                    "city": event.city,
                    "area_label": event.area_label,
                    "exact_address": event.exact_address,
                    "lat": event.lat,
                    "lng": event.lng,
                    "starts_at": _iso(event.starts_at),
                    "ends_at": _iso(event.ends_at),
                    "capacity": event.capacity,
                    "adults_only": event.adults_only,
                    "status": event.status,
                    "cancelled_at": _iso(event.cancelled_at),
                    "created_at": _iso(event.created_at),
                    "updated_at": _iso(event.updated_at),
                }
                for event in account.hosted_community_events.all()
            ],
            "memberships": [
                {
                    "event_id": str(membership.event_id),
                    "message": membership.message,
                    "status": membership.status,
                    "requested_at": _iso(membership.requested_at),
                    "decided_at": _iso(membership.decided_at),
                    "updated_at": _iso(membership.updated_at),
                }
                for membership in account.community_event_memberships.all()
            ],
            "created_teams": [
                {
                    "id": str(team.id),
                    "event_id": str(team.event_id),
                    "client_id": str(team.client_id),
                    "name": team.name,
                    "created_at": _iso(team.created_at),
                    "updated_at": _iso(team.updated_at),
                }
                for team in account.created_community_event_teams.all()
            ],
            "team_memberships": [
                {
                    "id": str(membership.id),
                    "event_id": str(membership.event_id),
                    "team_id": str(membership.team_id),
                    "team_name": membership.team.name,
                    "slot": membership.slot,
                    "joined_at": _iso(membership.joined_at),
                }
                for membership in account.community_event_team_memberships.all()
            ],
        },
        "visits": [_export_visit_item(visit) for visit in account.pub_visits.all()],
        "ratings": [_rating_item(rating) for rating in account.pub_ratings.all()],
        "removed_ratings": [
            _removal_item(tombstone) for tombstone in account.pub_rating_tombstones.all()
        ],
        "favorites": [_favorite_item(favorite) for favorite in account.pub_favorites.all()],
        "removed_favorites": [
            _removal_item(tombstone) for tombstone in account.pub_favorite_tombstones.all()
        ],
        "visited_marks": [_visited_mark_item(mark) for mark in account.pub_visited_marks.all()],
        "removed_visited_marks": [
            _removal_item(tombstone) for tombstone in account.pub_visited_mark_tombstones.all()
        ],
        "community_contributions": [
            {
                "client_id": str(row.client_id),
                "kind": row.kind,
                "cache_key": row.cache_key,
                "name": row.name,
                "lat": row.lat,
                "lng": row.lng,
                "payload": row.payload,
                "created_at": _iso(row.created_at),
            }
            for row in account.contribution_logs.all()
        ],
        "pub_reports": [
            {
                "cache_key": report.cache_key,
                "external_id": report.external_id,
                "name": report.name,
                "lat": report.lat,
                "lng": report.lng,
                "city": report.city,
                "address": report.address,
                "reason": report.reason,
                "active": report.active,
                "created_at": _iso(report.created_at),
            }
            for report in account.pub_reports.all()
        ],
        "feedback_reports": [
            {
                "client_id": str(report.client_id),
                "category": report.category,
                "message": report.message,
                "contact_type": report.contact_type,
                "contact": report.contact,
                "app_version": report.app_version,
                "platform": report.platform,
                "os_version": report.os_version,
                "attachment_url": report.attachment_url,
                "status": report.status,
                "created_at": _iso(report.created_at),
            }
            for report in account.feedback_reports.all()
        ],
        "content_reports_made": [
            {
                "target_account_id": (
                    str(report.target_account.public_id)
                    if report.target_account_id is not None
                    else None
                ),
                "reason": report.reason,
                "comment": report.comment,
                "status": report.status,
                "created_at": _iso(report.created_at),
            }
            for report in account.content_reports_made.all()
        ],
        # PubAmenityVote is a per-account, location-adjacent dataset (§8.5): the
        # owner's own export includes it (name/city/coords are what they supplied).
        "amenity_votes": [
            {
                "cache_key": vote.cache_key,
                "amenity_key": vote.amenity_key,
                "name": vote.name,
                "lat": vote.lat,
                "lng": vote.lng,
                "city": vote.city,
                "external_id": vote.external_id,
                "value": vote.value,
                "taxonomy_version": vote.taxonomy_version,
                "client_updated_at": _iso(vote.client_updated_at),
                "created_at": _iso(vote.created_at),
            }
            for vote in account.amenity_votes.all()
        ],
        "mapping_history": {
            "added_pubs": [
                {
                    "client_id": str(row.client_id),
                    "cache_key": row.cache_key,
                    "name": row.name,
                    "lat": row.lat,
                    "lng": row.lng,
                    "location_source": row.location_source,
                    "google_place_id": row.google_place_id,
                    "location_synced_at": _iso(row.location_synced_at),
                    "city": row.city,
                    "address": row.address,
                    "active": row.active,
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.added_pubs.all()
            ],
            "name_corrections": [
                {
                    "client_id": str(row.client_id),
                    "cache_key": row.cache_key,
                    "external_id": row.external_id,
                    "original_name": row.original_name,
                    "suggested_name": row.suggested_name,
                    "lat": row.lat,
                    "lng": row.lng,
                    "city": row.city,
                    "address": row.address,
                    "active": row.active,
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.pub_name_corrections.all()
            ],
            "amenity_vote_tombstones": [
                {
                    "cache_key": row.cache_key,
                    "pub_identity_key": row.pub_identity_key,
                    "amenity_key": row.amenity_key,
                    "name": row.name,
                    "client_updated_at": _iso(row.client_updated_at),
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.amenity_vote_tombstones.all()
            ],
            "amenity_xp_ledger": [
                {
                    "cache_key": row.cache_key,
                    "pub_identity_key": row.pub_identity_key,
                    "amenity_key": row.amenity_key,
                    "created_at": _iso(row.created_at),
                }
                for row in account.amenity_xp_ledger.all()
            ],
            "mapped_pubs": [
                {
                    "cache_key": row.cache_key,
                    "pub_identity_key": row.pub_identity_key,
                    "created_at": _iso(row.created_at),
                }
                for row in account.mapped_pubs.all()
            ],
            "completed_pubs": [
                {
                    "cache_key": row.cache_key,
                    "pub_identity_key": row.pub_identity_key,
                    "created_at": _iso(row.created_at),
                }
                for row in account.pub_completions.all()
            ],
            "community_xp_ledger": [
                {
                    "cache_key": row.cache_key,
                    "kind": row.kind,
                    "created_at": _iso(row.created_at),
                }
                for row in account.community_xp_ledger.all()
            ],
            "community_data": [
                {
                    "cache_key": row.cache_key,
                    "name": row.name,
                    "lat": row.lat,
                    "lng": row.lng,
                    "city": row.city,
                    "external_id": row.external_id,
                    "hours_json": row.hours_json,
                    "opening_hours_raw": row.opening_hours_raw,
                    "beers": row.beers,
                    "historical_beers": row.historical_beers,
                    "beer_menu_rotates": row.beer_menu_rotates,
                    "hours_updated_at": _iso(row.hours_updated_at),
                    "beers_updated_at": _iso(row.beers_updated_at),
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.community_data.all()
            ],
            "pub_beer_brands": [
                {
                    "cache_key": row.cache_key,
                    "name": row.name,
                    "lat": row.lat,
                    "lng": row.lng,
                    "city": row.city,
                    "external_id": row.external_id,
                    "brand_key": row.brand_key,
                    "brand_name": row.brand_name,
                    "last_price_czk": row.last_price_czk,
                    "last_volume_ml": row.last_volume_ml,
                    "source": row.source,
                    "active": row.active,
                    "last_seen_at": _iso(row.last_seen_at),
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.pub_beer_brands.all()
            ],
            "pub_beer_products": [
                {
                    "cache_key": row.cache_key,
                    "name": row.name,
                    "lat": row.lat,
                    "lng": row.lng,
                    "city": row.city,
                    "external_id": row.external_id,
                    "brand_key": row.brand_key,
                    "brand_name": row.brand_name,
                    "product_key": row.product_key,
                    "product_name": row.product_name,
                    "last_price_czk": row.last_price_czk,
                    "last_volume_ml": row.last_volume_ml,
                    "source": row.source,
                    "active": row.active,
                    "last_seen_at": _iso(row.last_seen_at),
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in account.pub_beer_products.all()
            ],
        },
        "photo_contests": {
            "entries": [
                {
                    "entry_id": str(row.public_id),
                    "contest_id": str(row.contest.public_id),
                    "photo_id": str(row.photo.public_id),
                    "period_start": _iso(row.contest.period_start),
                    "period_end": _iso(row.contest.period_end),
                    "final_rank": row.final_rank,
                    "final_votes": row.final_votes,
                    "created_at": _iso(row.created_at),
                }
                for row in account.photo_contest_entries.all()
            ],
            "votes": [
                {
                    "contest_id": str(row.contest.public_id),
                    "entry_id": str(row.entry.public_id),
                    "created_at": _iso(row.created_at),
                }
                for row in account.photo_contest_votes.all()
            ],
        },
    }


def _send_account_export(
    account_id: int,
    email: str,
    *,
    idempotency_key: str,
) -> bool:
    account = _load_export_account(Account.objects.get(pk=account_id))
    filename = f"na-pivo-export-{dj_timezone.now().date().isoformat()}.json"
    body = _export_account_data(account)
    json_bytes = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
    return emailer.send_account_export_email(
        email,
        filename=filename,
        json_bytes=json_bytes,
        idempotency_key=idempotency_key,
        locale=locale_for_account(account),
    )


def deliver_account_export_job(job: AccountExportJob) -> bool:
    """Deliver one leased job and persist its terminal/retry state."""

    try:
        credential = EmailCredential.objects.filter(
            account_id=job.account_id,
            email_verified=True,
        ).first()
        if credential is None:
            retry_account_export(job, error_code="verified_email_missing")
            return False
        sent = _send_account_export(
            job.account_id,
            credential.email,
            idempotency_key=f"account-export/{job.public_id}",
        )
        if not sent:
            logger.error(
                "account export delivery failed",
                extra={"event": "account_export_delivery_failed"},
            )
            retry_account_export(job, error_code="email_delivery_failed")
            return False
    except Exception:  # noqa: BLE001
        logger.exception(
            "account export worker failed",
            extra={"event": "account_export_worker_failed"},
        )
        retry_account_export(job, error_code="worker_exception")
        return False
    return mark_account_export_delivered(job)


def process_account_export_jobs(*, limit: int) -> tuple[int, int]:
    """Drain at most ``limit`` jobs; return delivered and retried counts."""

    delivered = 0
    retried = 0
    for _ in range(max(0, limit)):
        job = claim_account_export_job()
        if job is None:
            break
        if deliver_account_export_job(job):
            delivered += 1
        else:
            retried += 1
    return delivered, retried


def _dispatch_account_export(account_id: int, email: str) -> bool:
    job = AccountExportJob.objects.create(account_id=account_id)
    if not getattr(settings, "ACCOUNT_EXPORT_ASYNC", True):
        claimed = claim_account_export_job(job_id=job.pk)
        return claimed is not None and deliver_account_export_job(claimed)
    return bool(email)


class AccountExportView(APIView):
    """GET downloads data; POST sends the same export to the account e-mail."""

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account_export"

    def get(self, request: Request) -> Response:
        body = _export_account_data(_load_export_account(request.user))
        response = Response(body, status=status.HTTP_200_OK)
        response["Content-Disposition"] = 'attachment; filename="na-pivo-export.json"'
        response["Cache-Control"] = "no-store"
        response["Pragma"] = "no-cache"
        return response

    def post(self, request: Request) -> Response:
        account = request.user
        credential = EmailCredential.objects.filter(account=account).first()
        if credential is None:
            return Response(
                {
                    "code": "missing_email",
                    "detail": gettext("K účtu nemáme e-mail, kam bychom export poslali."),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not credential.email_verified:
            return Response(
                {
                    "code": "email_unverified",
                    "detail": gettext("Export e-mailem pošleme až na ověřený e-mail."),
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        email = credential.email

        sent = _dispatch_account_export(account.pk, email)
        if not sent:
            return Response(
                {
                    "code": "email_failed",
                    "detail": gettext("Export se nepodařilo odeslat e-mailem. Zkus to prosím znovu."),
                },
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response({"email": email}, status=status.HTTP_202_ACCEPTED)


class AccountView(APIView):
    """
    POST /v1/account

    Idempotently register (ensure) an anonymous device-bound account. The mobile
    app sends the device_id it generated and persisted locally; we get_or_create
    the Account and return it with a token. Re-posting a known device_id rotates
    and returns a fresh token only when the request already carries a valid Bearer
    token for that same account and the same deletion-authorization epoch.

    Unauthenticated by design — this is how a brand-new device gets its first
    credentials — but throttled per-IP (scope "account") to blunt scripted mass
    account creation.
    """

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account"

    def post(self, request: Request) -> Response:
        serializer = AccountRegisterSerializer(data=request.data)
        if not serializer.is_valid():
            raw_device_id = request.data.get("device_id")
            device_id_already_existed = bool(
                isinstance(raw_device_id, str)
                and raw_device_id
                and Account.objects.filter(device_id=raw_device_id).exists()
            )
            _log_account_bootstrap_failure(
                "invalid_request",
                device_id_already_existed=device_id_already_existed,
            )
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        device_id = serializer.validated_data["device_id"]
        device_id_already_existed = False
        try:
            # Idempotent on the device_id UNIQUE constraint: under a concurrent
            # first-registration race, get_or_create wraps the INSERT in a
            # savepoint and re-SELECTs on IntegrityError, so a lost-response retry
            # never creates a duplicate Account.
            #
            # Tokens live in AuthToken now (kind=device for this bootstrap path).
            # Only the SHA-256 hash is stored, so a raw token cannot be recovered.
            # A known device_id is therefore allowed to rotate only when the caller
            # proves possession of a token for this same account. ``device_id`` is
            # an identifier, not a secret, so there is deliberately no zero-token
            # recovery path: credential login/reset is the recovery mechanism for
            # a claimed account, and an unclaimed account cannot be safely proven.
            with transaction.atomic():
                account, created = Account.objects.select_for_update().get_or_create(
                    device_id=device_id
                )
                device_id_already_existed = not created
                if created:
                    raw_token = accounts.issue_token(account, kind=AuthToken.Kind.DEVICE)
                else:
                    auth_result = AccountTokenAuthentication().authenticate(request)
                    if auth_result is None:
                        _log_account_bootstrap_failure(
                            "token_missing", device_id_already_existed=True
                        )
                        return Response(
                            {"detail": "Authentication credentials were not provided."},
                            status=status.HTTP_401_UNAUTHORIZED,
                            headers={"WWW-Authenticate": "Bearer"},
                        )

                    authenticated_account, presented_token = auth_result
                    if authenticated_account.pk != account.pk:
                        _log_account_bootstrap_failure(
                            "token_mismatch", device_id_already_existed=True
                        )
                        return Response(
                            {"detail": "Bearer token does not match device account."},
                            status=status.HTTP_403_FORBIDDEN,
                        )

                    # Re-read the capability under the same transaction and the
                    # already-held Account lock. A credential proof advances the
                    # account epoch; allowing an older token to mint at the newer
                    # epoch would launder stale DELETE authorization into a fresh
                    # destructive capability.
                    presented_auth_token = (
                        AuthToken.objects.select_for_update()
                        .filter(token_hash=hash_account_token(presented_token))
                        .first()
                    )
                    if (
                        presented_auth_token is None
                        or presented_auth_token.account_id != account.pk
                        or presented_auth_token.is_expired
                        or presented_auth_token.deletion_epoch != account.deletion_epoch
                    ):
                        _log_account_bootstrap_failure(
                            "stale_deletion_epoch", device_id_already_existed=True
                        )
                        return Response(
                            {
                                "code": "stale_account_session",
                                "detail": gettext("Účet se mezitím znovu přihlásil. Přihlas se znovu."),
                            },
                            status=status.HTTP_409_CONFLICT,
                        )

                    # Keep the presented token as a recovery path if the response
                    # is lost. A later successful rotation prunes older device
                    # tokens, while session tokens remain untouched.
                    raw_token = accounts.issue_token(account, kind=AuthToken.Kind.DEVICE)
                    accounts.prune_device_tokens(
                        account, keep_raw_tokens=(presented_token, raw_token)
                    )
                    account.save(update_fields=["last_seen_at"])
        except AuthenticationFailed as exc:
            _log_account_bootstrap_failure(
                "token_invalid",
                device_id_already_existed=device_id_already_existed,
            )
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_401_UNAUTHORIZED,
                headers={"WWW-Authenticate": "Bearer"},
            )
        except Exception as exc:  # noqa: BLE001
            _log_account_bootstrap_failure(
                "unexpected_error",
                device_id_already_existed=device_id_already_existed,
            )
            logger.error(
                "account: unexpected error registering account (%s)",
                type(exc).__name__,
            )
            return _internal_error()

        # The raw token is injected here — it is never a model field, never stored.
        body = dict(AccountSerializer(account).data)
        body["token"] = raw_token
        body["created"] = created
        return Response(
            body,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


def _first_error_detail_and_code(errors) -> tuple[str, str | None]:
    """Pull the first human message + machine code out of a DRF errors dict.

    DRF wraps each message in an ``ErrorDetail`` whose ``.code`` carries the
    stable code we attached in ``validate_nickname`` (e.g. ``nickname_taken``).
    Returns ``(detail, code)`` where ``code`` is ``None`` for generic field
    errors that have no custom code (so the caller falls back to the raw dict).
    """
    for value in errors.values():
        items = value if isinstance(value, list) else [value]
        for item in items:
            code = getattr(item, "code", None)
            # DRF's default field codes ('required', 'invalid', 'null', 'blank',
            # 'max_length', 'min_length') are not our nickname_* contract codes;
            # only surface a code that looks like ours.
            if isinstance(code, str) and code.startswith("nickname_"):
                return str(item), code
            return str(item), None
    return gettext("Neplatný požadavek."), None


class AccountMeView(APIView):
    """
    GET/PATCH /v1/account/me

    Return or update the account that owns the supplied Bearer token.
    Token-authenticated; never echoes the token back. This is the scaffolding
    future per-user features build on.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account"

    def get(self, request: Request) -> Response:
        # request.user is the authenticated Account instance. Pass the request as
        # context so avatar_url is built absolute (the highest-leverage bug).
        return Response(
            AccountMeSerializer(request.user, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    def patch(self, request: Request) -> Response:
        serializer = AccountUpdateSerializer(
            request.user,
            data=request.data,
            partial=True,
        )
        if not serializer.is_valid():
            # A nickname validation error carries a stable machine code (set by
            # AccountUpdateSerializer.validate_nickname); surface it as
            # {detail, code} like the auth endpoints, not DRF's field-error dict.
            detail, code = _first_error_detail_and_code(serializer.errors)
            if code:
                # nickname_taken is a 409 (a uniqueness conflict), matching both
                # the DB IntegrityError backstop below and the contract; the other
                # nickname_* codes (invalid/reserved/too_short/too_long) are 400.
                http_status = (
                    status.HTTP_409_CONFLICT
                    if code == "nickname_taken"
                    else status.HTTP_400_BAD_REQUEST
                )
                return Response({"detail": detail, "code": code}, status=http_status)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        # Re-saving the already persisted nickname/display_name (compared on
        # normalized serializer values) is a true no-op, not authoring. Any real
        # change to either field — including one hidden in a mixed payload —
        # gates the whole request before mutation.
        nickname_changed = (
            "nickname" in data and data["nickname"] != request.user.nickname
        )
        display_name_changed = (
            "display_name" in data
            and (data["display_name"] or "") != (request.user.display_name or "")
        )
        authors_public_profile = (
            nickname_changed
            or display_name_changed
            or (
                "is_public" in data
                and data["is_public"] is True
                and request.user.is_public is not True
            )
        )
        if authors_public_profile:
            precondition = ugc_consent_precondition(request)
            if precondition is not None:
                return precondition

        # True no-op: when EVERY validated field already matches the persisted
        # Account (normalized where model semantics require it, e.g. display_name
        # empty string vs None), skip serializer.save entirely — last_seen_at is
        # auto_now, so a redundant UPDATE would still churn the row.
        def _field_unchanged(key: str, value) -> bool:
            current = getattr(request.user, key)
            if key == "display_name":
                return (value or "") == (current or "")
            return value == current

        all_fields_unchanged = all(
            _field_unchanged(key, value) for key, value in data.items()
        )
        if not all_fields_unchanged:
            try:
                account = serializer.save()
            except IntegrityError:
                # DB UniqueConstraint backstop for a nickname TOCTOU race.
                return Response(
                    {
                        "detail": gettext("Tuto přezdívku už někdo používá."),
                        "code": "nickname_taken",
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            except AccountError as exc:
                return _coded_error(exc)
        else:
            account = request.user
        # Remember the app language so push, e-mail and cron code paths (which
        # have no Accept-Language header) can write in the reader's language.
        remember_account_locale(account, current_locale())
        return Response(
            AccountMeSerializer(account, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    def delete(self, request: Request) -> Response:
        """Delete the account — required in-app by the App Store and Google Play.

        Soft-delete with a grace window: revoke every token, revoke the Apple
        token (Apple mandates it), mark the account pending-deletion, and email a
        cancel-by date. The ``purge_deleted_accounts`` command hard-purges after
        the window; signing back in within it reactivates the account.
        """
        operation_id, operation_id_valid = _account_deletion_operation_id(
            request,
            include_body=True,
        )
        if not operation_id_valid:
            return Response(
                {
                    "detail": gettext("operation_id musí být náhodné UUIDv4."),
                    "code": "invalid_operation_id",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            # Serialize concurrent retries for this account.  For an operation
            # id, get_or_create also reserves the globally unique capability
            # before external deletion work; the provisional INSERT is inside
            # this outer transaction and cannot become visible/durable unless
            # schedule_deletion succeeds and the whole transaction commits.  A
            # cross-account collision therefore returns 409 before deletion work,
            # even when two requests race on different Account rows.
            operation_conflict = False
            with transaction.atomic():
                account = Account.objects.select_for_update().get(pk=request.user.pk)
                authenticated_deletion_epoch = getattr(
                    request._request,
                    "na_pivo_deletion_epoch",
                    None,
                )
                if authenticated_deletion_epoch != account.deletion_epoch:
                    return Response(
                        {
                            "detail": gettext(
                                "Účet se mezitím znovu přihlásil. Nejdřív se "
                                "přihlas znovu a pak zopakuj smazání."
                            ),
                            "code": "deletion_epoch_cancelled",
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                fingerprint = account_deletion_fingerprint(account.public_id)
                should_schedule = operation_id is None
                if operation_id is not None:
                    try:
                        # Nested atomic: a lost get_or_create race (concurrent
                        # INSERT of the same capability) rolls back only this
                        # savepoint, keeping the outer transaction usable.
                        with transaction.atomic():
                            completed_operation, proof_created = (
                                AccountDeletionOperation.objects.get_or_create(
                                    operation_id=operation_id,
                                    defaults={"account_fingerprint": fingerprint},
                                )
                            )
                    except IntegrityError:
                        # The concurrent winner committed; re-read its proof
                        # and apply the same fingerprint ownership check below.
                        completed_operation = (
                            AccountDeletionOperation.objects.filter(
                                operation_id=operation_id
                            ).first()
                        )
                        proof_created = False
                    operation_conflict = not proof_created and (
                        completed_operation is None
                        or not account_deletion_fingerprint_matches(
                            completed_operation.account_fingerprint,
                            account.public_id,
                        )
                    )
                    should_schedule = proof_created
                if not operation_conflict and should_schedule:
                    accounts.schedule_deletion(account)
        except Exception as exc:  # noqa: BLE001
            # A database/storage exception may echo INSERT parameters, including
            # the deletion operation id. That UUID is a bearer-like recovery
            # capability, so never interpolate the exception or attach a
            # traceback that could serialize it into production logs.
            logger.error("account delete failed (%s)", type(exc).__name__)
            return _internal_error()
        if operation_conflict:
            return Response(
                {
                    "detail": gettext("operation_id už patří jinému požadavku."),
                    "code": "operation_id_reused",
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class AccountUGCConsentView(APIView):
    """
    PUT /v1/account/me/ugc-consent

    Record the account's acceptance of the current UGC policy version.
    Token-authenticated; idempotent — a repeat acceptance of the current
    version never moves the stored timestamp. A stale ``version`` answers
    409 so the client re-fetches the terms before retrying.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account"

    def put(self, request: Request) -> Response:
        serializer = UGCConsentRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        current_version = settings.UGC_POLICY_VERSION
        if serializer.validated_data["version"] != current_version:
            return Response(
                {
                    "code": "ugc_policy_update_required",
                    "detail": gettext("Pravidla pro sdílený obsah se změnila. Potvrď je znovu."),
                },
                status=status.HTTP_409_CONFLICT,
            )

        with transaction.atomic():
            account = Account.objects.select_for_update().get(pk=request.user.pk)
            if (
                account.ugc_terms_version != current_version
                or account.ugc_terms_accepted_at is None
            ):
                account.ugc_terms_version = current_version
                account.ugc_terms_accepted_at = dj_timezone.now()
                account.save(update_fields=["ugc_terms_version", "ugc_terms_accepted_at"])

        return Response(
            {"ugc_consent": ugc_consent_snapshot(account)},
            status=status.HTTP_200_OK,
        )


def _account_deletion_operation_id(
    request: Request,
    *,
    include_body: bool,
) -> tuple[uuid.UUID | None, bool]:
    """Read one consistent UUIDv4 deletion capability from supported inputs.

    New clients use ``X-Account-Deletion-Operation-Id`` so the capability stays
    out of URLs.  JSON, query-string, and standard Idempotency-Key aliases keep
    the protocol usable across older/network-specific clients, while omission
    remains valid for released mobile versions.  If more than one location is
    supplied they must resolve to the same UUID.
    """

    raw_values: list[object] = []
    for header in ("Idempotency-Key", "X-Account-Deletion-Operation-Id"):
        value = request.headers.get(header)
        if value is not None:
            raw_values.append(value)

    if "operation_id" in request.query_params:
        raw_values.append(request.query_params.get("operation_id"))

    if include_body and hasattr(request.data, "get") and "operation_id" in request.data:
        raw_values.append(request.data.get("operation_id"))

    if not raw_values:
        return None, True

    parsed_values: set[uuid.UUID] = set()
    for raw_value in raw_values:
        serializer = AccountDeletionOperationSerializer(data={"operation_id": raw_value})
        if not serializer.is_valid():
            return None, False
        parsed_values.add(serializer.validated_data["operation_id"])

    if len(parsed_values) != 1:
        return None, False
    return next(iter(parsed_values)), True


class AccountDeletionStatusView(APIView):
    """Return only whether an opaque account-deletion operation completed.

    This endpoint intentionally has no authentication and never returns account
    attributes, timestamps, error distinctions, or a 404.  Unknown and malformed
    capabilities are indistinguishable (``{"complete": false}``), preventing an
    account-enumeration oracle; UUIDv4 entropy protects valid proofs.
    """

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account"

    def get(self, request: Request) -> Response:
        operation_id, operation_id_valid = _account_deletion_operation_id(
            request,
            include_body=False,
        )
        complete = bool(
            operation_id_valid
            and operation_id is not None
            and AccountDeletionOperation.objects.filter(operation_id=operation_id).exists()
        )
        return Response({"complete": complete}, status=status.HTTP_200_OK)


class RestorePurchasesView(APIView):
    """
    POST /v1/account/me/purchases/restore

    Store purchase identifiers on the account so a future Na Pivo+ verifier can
    restore entitlements across devices. This endpoint deliberately does not
    unlock Plus by itself; without App Store / Play verification it marks the
    subscription state as pending_verification.
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "account"

    def post(self, request: Request) -> Response:
        serializer = RestorePurchasesRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        account = request.user
        account.subscription_platform = data["platform"]
        account.subscription_product_id = data.get("product_id") or ""
        account.subscription_original_transaction_id = (
            data.get("original_transaction_id") or data.get("transaction_id") or ""
        )
        account.subscription_expires_at = data.get("expires_at")
        account.subscription_status = Account.SubscriptionStatus.PENDING_VERIFICATION
        account.subscription_updated_at = dj_timezone.now()
        account.save(
            update_fields=[
                "subscription_platform",
                "subscription_product_id",
                "subscription_original_transaction_id",
                "subscription_expires_at",
                "subscription_status",
                "subscription_updated_at",
                "last_seen_at",
            ]
        )
        return Response(
            AccountMeSerializer(account, context={"request": request}).data,
            status=status.HTTP_202_ACCEPTED,
        )


class AccountAvatarView(APIView):
    """
    PUT/POST/DELETE /v1/account/me/avatar

    Upload, replace, or remove the authenticated account's avatar. The upload is
    ``multipart/form-data`` with a single ``avatar`` file part (jpeg/png/webp/heic
    accepted, but the server NEVER trusts the declared type — every image is
    re-decoded and re-encoded to a 256px square webp with EXIF stripped). POST is
    accepted as a mobile alias for PUT. DELETE resets to the initials fallback and
    is idempotent (200 even when there was no avatar).

    ``parser_classes`` is overridden LOCALLY to MultiPartParser — the global
    default stays JSON-only so no other endpoint is affected.
    """

    authentication_classes = [AccountTokenAuthentication, WebSessionAuthentication]
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "avatar"

    def _store(self, request: Request) -> Response:
        precondition = ugc_consent_precondition(request)
        if precondition is not None:
            return precondition

        upload = request.FILES.get("avatar")
        if upload is None:
            return Response(
                {"detail": gettext("Chybí soubor s obrázkem."), "code": "avatar_missing"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            accounts.set_avatar(request.user, upload)
        except AccountError as exc:
            return _coded_error(exc)
        return Response(
            AccountMeSerializer(request.user, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    def put(self, request: Request) -> Response:
        return self._store(request)

    def post(self, request: Request) -> Response:
        # Mobile alias for PUT (some HTTP clients can't send multipart PUT).
        return self._store(request)

    def delete(self, request: Request) -> Response:
        accounts.clear_avatar(request.user)
        return Response(
            AccountMeSerializer(request.user, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


def _menu_scan_count_today(account_id: int, now) -> int:
    """Increment and return this account's menu-scan count since UTC midnight.

    A per-account daily sub-cap bounds how much of the shared OpenRouter daily
    pool one actor can drain (defence-in-depth behind the per-minute throttle and
    the process-wide cap). Backed by the Django cache, so — like every cache-backed
    counter and throttle here — it is per-process under the default LocMemCache; a
    shared cache (Redis/Memcached) makes it exact across workers.
    """
    key = f"menu_scan:acct:{account_id}:{now:%Y%m%d}"
    # add() seeds the key with a >24h TTL only on the day's first call; it is a
    # no-op afterwards so the TTL keeps counting from that first request.
    default_cache.add(key, 0, timeout=60 * 60 * 25)
    try:
        return default_cache.incr(key)
    except ValueError:
        # The key expired between add() and incr(); treat this as today's first.
        default_cache.set(key, 1, timeout=60 * 60 * 25)
        return 1


class _MenuScanUploadLimitHandler(FileUploadHandler):
    """Stop a menu-scan file upload once it exceeds the configured byte cap."""

    def __init__(self, request, max_bytes: int) -> None:
        super().__init__(request)
        self.max_bytes = max_bytes
        self.total_bytes = 0

    def receive_data_chunk(self, raw_data: bytes, start: int) -> bytes:  # noqa: ARG002
        self.total_bytes += len(raw_data)
        if self.total_bytes > self.max_bytes:
            self.request.META["MENU_SCAN_UPLOAD_TOO_LARGE"] = "1"
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size: int):  # noqa: ANN201
        return None


def _menu_scan_too_large_response() -> Response:
    return Response(
        {"detail": gettext("Fotka je příliš velká."), "code": "image_too_large"},
        status=status.HTTP_400_BAD_REQUEST,
    )


def _menu_scan_vision_unavailable() -> Response:
    return Response(
        {
            "detail": gettext("Skenování menu teď nejede, zkus to za chvíli."),
            "code": "vision_unavailable",
        },
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _menu_scan_daily_cap_response() -> Response:
    return Response(
        {
            "detail": gettext("Skenování menu má pro dnešek vyčerpaný limit. Zkus to zítra."),
            "code": "daily_cap",
        },
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _menu_scan_request_too_large(request: Request) -> bool:
    """Return True when Content-Length is over the whole-request menu cap."""
    raw_length = request.META.get("CONTENT_LENGTH")
    if raw_length in (None, ""):
        return False
    try:
        content_length = int(raw_length)
    except TypeError, ValueError:
        return False
    return content_length > settings.MENU_SCAN_MAX_REQUEST_BYTES


def _install_menu_scan_upload_limit(request: Request) -> None:
    """Install a streaming file cap before request.FILES triggers multipart parse."""
    django_request = request._request
    if django_request.META.get("MENU_SCAN_UPLOAD_LIMIT_INSTALLED") == "1":
        return
    django_request.upload_handlers.insert(
        0,
        _MenuScanUploadLimitHandler(django_request, settings.MENU_SCAN_MAX_UPLOAD_BYTES),
    )
    django_request.META["MENU_SCAN_UPLOAD_LIMIT_INSTALLED"] = "1"


class MenuScanView(APIView):
    """
    POST /v1/pub-menu-scan

    Accept a photo of a pub beer menu (``multipart/form-data`` with a single
    ``image`` file part), send it to an AI vision model via OpenRouter, and return
    the extracted beers for the user to review.

    This is a PURE extraction helper: NO DB writes, NO XP, NO image storage. The
    user reviews/edits the result in ContributeScreen and the existing
    ``POST /v1/pub-community`` path does the actual save + XP.

    ``parser_classes`` is overridden LOCALLY to MultiPartParser (the global default
    stays JSON-only). The endpoint degrades gracefully: when the OpenRouter key is
    unset or the model is unreachable it returns 503 rather than 500/crashing.

    Responses
    ---------
    200 ``{"beers": [...], "drinks": [{"drink_type", "name", ...}], "model": <str>}``
        ``beers`` stays capped at 12 for released clients; ``drinks`` contains
        up to 24 categorized items for current clients.
    400 ``{"detail", "code": image_missing | image_invalid | image_too_large}``
    429 default DRF throttle response (scope ``menu_scan``).
    503 ``{"detail", "code": vision_unavailable | daily_cap}``
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "menu_scan"

    def post(self, request: Request) -> Response:
        if _menu_scan_request_too_large(request):
            return _menu_scan_too_large_response()

        _install_menu_scan_upload_limit(request)
        upload = request.FILES.get("image")
        if request._request.META.get("MENU_SCAN_UPLOAD_TOO_LARGE") == "1":
            return _menu_scan_too_large_response()
        if upload is None:
            return Response(
                {"detail": gettext("Chybí fotka menu."), "code": "image_missing"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            jpeg_bytes = validate_and_prepare_image(upload)
        except MenuScanError as exc:
            return _coded_error(exc)

        # Feature degrades gracefully when the vision key is unconfigured.
        if not settings.OPENROUTER_API_KEY:
            return _menu_scan_vision_unavailable()

        # Per-account daily cap: bounds how much of the shared OpenRouter pool one
        # actor can drain before the (cheaply mintable) per-account throttle. Reuses
        # the existing "daily_cap" code so released clients need no change.
        cap = settings.MENU_SCAN_DAILY_PER_ACCOUNT_CAP
        account_id = getattr(request.user, "pk", None)
        if (
            cap
            and account_id is not None
            and _menu_scan_count_today(account_id, datetime.now(tz=UTC)) > cap
        ):
            return _menu_scan_daily_cap_response()

        try:
            drinks = extract_drinks_from_image(jpeg_bytes)
        except OpenRouterDailyCapExceededError:
            return _menu_scan_daily_cap_response()
        except OpenRouterUnavailableError, requests.RequestException:
            return _menu_scan_vision_unavailable()

        # ``beers`` remains byte-for-byte compatible for released clients. New
        # clients use the categorized ``drinks`` list for private logging.
        beers = [
            {key: drink[key] for key in ("name", "price_czk", "volume_ml")}
            for drink in drinks
            if drink["drink_type"] == DrinkLog.DrinkType.BEER
        ][:12]
        payload = MenuScanResultSerializer(
            {"beers": beers, "drinks": drinks, "model": settings.OPENROUTER_MODEL}
        ).data
        return Response(payload, status=status.HTTP_200_OK)


class NicknameAvailableView(APIView):
    """
    GET /v1/account/nickname-available?nickname=<candidate>

    Probe whether a nickname can be claimed. Public (AllowAny) with OPTIONAL auth:
    when a Bearer token is supplied, the caller's OWN current nickname reports as
    available (so the edit screen doesn't flag the unchanged value as taken).
    Returns ``200 {nickname, available, reason}``; ``400`` when the param is
    missing. Throttled per-IP (scope ``nickname_check``).
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "nickname_check"

    def get(self, request: Request) -> Response:
        nickname = request.query_params.get("nickname")
        if nickname is None or not nickname.strip():
            return Response(
                {"detail": gettext("Chybí parametr 'nickname'."), "code": "nickname_missing"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        nickname = nickname.strip()
        account = request.user if isinstance(request.user, Account) else None
        available, reason = accounts.check_nickname(nickname, account=account)
        return Response(
            {"nickname": nickname, "available": available, "reason": reason},
            status=status.HTTP_200_OK,
        )


# ---------------------------------------------------------------------------
# Pub amenities ("Zmapuj hospodu")
# ---------------------------------------------------------------------------


def _amenity_status(yes: int, no: int) -> tuple[str, float]:
    """Map (yes, no) vote counts to a (status, confidence) pair (§5.4).

    Pure + env-tunable. Below AMENITY_MIN_VOTES the fact stays "unknown" (the
    completeness meter still ticks via the moving confidence); a minority share
    >= AMENITY_DISPUTE_RATIO marks it "disputed". Confidence is agreement×volume,
    rounded to 4, so the Nth confirming voter barely moves it (diminishing
    reward for confirming known facts).
    """
    total = yes + no
    if total == 0:
        return (PubAmenity.Status.UNKNOWN, 0.0)
    majority, minority = max(yes, no), min(yes, no)
    agreement = majority / total  # 0.5..1.0
    volume = total / (total + 2)  # diminishing-returns weight
    confidence = round(agreement * volume, 4)  # 0.0..1.0
    if total < settings.AMENITY_MIN_VOTES:
        return (PubAmenity.Status.UNKNOWN, confidence)  # 1-2 votes: meter ticks, not yet truth
    if minority / total >= settings.AMENITY_DISPUTE_RATIO:
        return (PubAmenity.Status.DISPUTED, confidence)
    return ((PubAmenity.Status.YES if yes >= no else PubAmenity.Status.NO), confidence)


def _active_amenity_keys() -> set[str]:
    """The set of currently-active AmenityKind keys (the read/write allow-list)."""
    return set(AmenityKind.objects.filter(active=True).values_list("key", flat=True))


def _mapper_counters(stats: AccountUsageStats) -> dict:
    """The Mapér counter payload fed to ``maper_snapshot``."""
    return {
        "mapped_pubs_count": stats.mapped_pubs_count,
        "amenity_votes_count": stats.amenity_votes_count,
        "first_mapper_count": stats.first_mapper_count,
        "completed_pubs_count": stats.completed_pubs_count,
    }


def _recompute_amenity_aggregate(
    cache_key: str,
    pub_identity_key: str,
    amenity_key: str,
    account: Account,
    data: dict,
) -> tuple[PubAmenity, bool]:
    """Recompute the PubAmenity aggregate for one (cache_key, amenity_key).

    Must be called inside a transaction. get_or_create the aggregate row, then
    select_for_update it so concurrent voters on a hot pub serialize and counts
    never lost-update (§5.3). Returns (aggregate, was_first_map) where
    was_first_map is True only when THIS call created the row. first_mapper /
    first_mapped_at are set ONLY on creation and NEVER reassigned.
    """
    now = dj_timezone.now()
    agg, created = PubAmenity.objects.get_or_create(
        pub_identity_key=pub_identity_key,
        amenity_key=amenity_key,
        defaults={
            "cache_key": cache_key,
            "name": data.get("name") or "",
            "lat": data["lat"],
            "lng": data["lng"],
            "city": data.get("city") or "",
            "external_id": data.get("external_id") or "",
            "first_mapper": account,
            "first_mapped_at": now,
            "last_updated": now,
        },
    )
    # Lock THIS aggregate row (it exists now) so the recount is atomic on both
    # backends without relying on locking a phantom (not-yet-existing) vote row.
    agg = PubAmenity.objects.select_for_update().get(pk=agg.pk)

    votes = PubAmenityVote.objects.filter(
        pub_identity_key=pub_identity_key,
        amenity_key=amenity_key,
    )
    counts = votes.aggregate(
        yes_count=Count("id", filter=Q(value=PubAmenityVote.Value.YES)),
        no_count=Count("id", filter=Q(value=PubAmenityVote.Value.NO)),
    )
    yes_count = int(counts["yes_count"] or 0)
    no_count = int(counts["no_count"] or 0)

    agg.yes_count = yes_count
    agg.no_count = no_count
    agg.distinct_voter_count = yes_count + no_count  # one vote per account by unique constraint
    agg.status, agg.confidence = _amenity_status(yes_count, no_count)
    # Keep the denormalised identity fresh from the latest vote (dominant name).
    agg.name = data.get("name") or agg.name
    agg.lat = data["lat"]
    agg.lng = data["lng"]
    agg.city = data.get("city") or agg.city
    agg.external_id = data.get("external_id") or agg.external_id
    agg.last_updated = now
    # first_mapper / first_mapped_at are NEVER touched after creation.
    agg.save(
        update_fields=[
            "name",
            "lat",
            "lng",
            "city",
            "external_id",
            "yes_count",
            "no_count",
            "distinct_voter_count",
            "status",
            "confidence",
            "last_updated",
            "updated_at",
        ]
    )
    return agg, created


def _account_completed_pub(account: Account, pub_identity_key: str, active_keys: set[str]) -> bool:
    """Whether this account has answered every active amenity for this pub.

    The public completeness meter still depends on aggregate confidence, but the
    Pořádkumil badge copy is personal: "Zmapuj jednu hospodu naplno". A user who
    fills every visible row should unlock it even when the crowd has not reached
    AMENITY_MIN_VOTES yet. Deactivated kinds never block completion.
    """
    if not active_keys:
        return False
    answered = set(
        PubAmenityVote.objects.filter(
            account=account,
            pub_identity_key=pub_identity_key,
            amenity_key__in=active_keys,
        ).values_list("amenity_key", flat=True)
    )
    return active_keys.issubset(answered)


def _first_touched_pub_count_today(account: Account, now) -> int:
    """Distinct pubs this account FIRST cast a vote on since UTC midnight.

    The daily soft cap (AMENITY_MAX_PUBS_PER_DAY) is on distinct pubs first
    touched today, to blunt first-mapper farming. Counts the account's
    AccountMappedPub rows created today; a flip/re-vote never re-counts an
    already-mapped pub.
    """
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return AccountMappedPub.objects.filter(
        account=account,
        created_at__gte=start_of_day,
    ).count()


def _award_community_xp(
    account: Account,
    cache_key: str,
    pub_identity_key: str,
    kinds: set[str],
) -> int:
    """Award first-fact Mapér XP for opening-hours / beers contributions and
    return the XP this request paid (the wire ``xp_awarded``).

    Mirrors :func:`_award_mapper_xp`'s durable-ledger idempotency: each kind pays
    ``MAPER_XP_FIRST_FACT`` AT MOST ONCE per (account, cache_key, kind) via
    :class:`PubCommunityXpLedger`, so a later edit or a retried offline POST pays
    0. F()-increments AccountUsageStats (never a read-modify-write on the hot
    Account row).

    The pub also counts toward ``distinct_mapped_pubs`` the first time the account
    touches it through ANY channel — reusing the shared :class:`AccountMappedPub`
    marker keeps an hours contribution and an amenity vote on the same pub from
    double-counting it. No first-mapper / pub-complete bonuses apply here: those
    are amenity-aggregate concepts, and hours/beers are last-writer-wins data.
    """
    _mapped_pub, is_new_pub = AccountMappedPub.objects.get_or_create(
        account=account,
        pub_identity_key=pub_identity_key,
        defaults={"cache_key": cache_key},
    )

    xp_awarded = 0
    facts = 0
    for kind in kinds:
        _ledger, pays_base = PubCommunityXpLedger.objects.get_or_create(
            account=account,
            cache_key=cache_key,
            kind=kind,
        )
        if pays_base:
            xp_awarded += settings.MAPER_XP_FIRST_FACT
            facts += 1

    inc: dict[str, object] = {}
    if facts:
        inc["amenity_votes_count"] = F("amenity_votes_count") + facts
    if is_new_pub:
        inc["mapped_pubs_count"] = F("mapped_pubs_count") + 1
    if xp_awarded > 0:
        inc["mapper_xp"] = F("mapper_xp") + xp_awarded

    if inc:
        stats, _ = AccountUsageStats.objects.get_or_create(account=account)
        AccountUsageStats.objects.filter(pk=stats.pk).update(**inc)

    return xp_awarded


def _award_mapper_xp(
    account: Account,
    cache_key: str,
    pub_identity_key: str,
    amenity_key: str,
    vote: PubAmenityVote,
    was_first_map: bool,
    active_keys: set[str],
    now,
) -> int:
    """Award server-authoritative Mapér XP for one applied vote and return the
    total XP this write paid (the wire ``xp_awarded``). Must run inside the vote
    transaction. F()-increments AccountUsageStats (never a read-modify-write on
    the hot Account row).

    Idempotency is anchored on DURABLE markers that outlive the vote row (§7.3),
    NOT on PubAmenityVote.awarded_xp — a retraction HARD-deletes the vote row, so
    a per-row gate would be reset and let a retract-then-revote re-farm:
      * base per-fact XP and the distinct-pub / first-fact counters are gated on
        the per-(account, pub_identity_key, amenity_key) :class:`AmenityXpLedger` row,
        which is created on first pay and never deleted;
      * the pub-complete bonus is gated on the per-(account, pub_identity_key)
        :class:`AccountPubCompletion` row, paid at most once per (account, pub).

    Award rules (§7.3):
      * base per-fact XP is paid AT MOST ONCE per (account, pub_identity_key,
        amenity_key) — a flip/re-vote/retract-then-revote pays 0;
      * the base is ``first_fact`` (this account created the aggregate) or
        ``confirm`` (someone already answered it);
      * ``first_mapper_bonus`` is added when this write set the immutable
        aggregate first_mapper to this account (``was_first_map``), UNLESS the
        account is over the daily distinct-pub cap (soft anti-farm: accept the
        vote, suppress only the bonus — §7.3);
      * ``pub_complete_bonus`` is paid once when this fresh fact brings the pub to
        100% completeness.

    Counters incremented:
      * ``amenity_votes_count`` + 1 only when base XP is first paid for the row;
      * ``mapped_pubs_count`` + 1 the first time the account votes on a new pub;
      * ``first_mapper_count`` + 1 on a first-map (regardless of bonus suppression);
      * ``completed_pubs_count`` + 1 on a pub-complete bonus.
    """
    # A pub is "new for the account" only when this durable per-pub marker is
    # created. The unique row makes mapped_pubs_count race-safe across concurrent
    # first votes for different amenities on the same pub.
    _mapped_pub, is_new_pub_for_account = AccountMappedPub.objects.get_or_create(
        account=account,
        pub_identity_key=pub_identity_key,
        defaults={"cache_key": cache_key},
    )

    # Durable base-XP gate: the first pay creates the ledger row; a flip/re-vote/
    # retract-then-revote finds it already present and pays 0.
    _ledger, pays_base = AmenityXpLedger.objects.get_or_create(
        account=account,
        pub_identity_key=pub_identity_key,
        amenity_key=amenity_key,
        defaults={"cache_key": cache_key},
    )

    xp_awarded = 0
    inc: dict[str, object] = {}

    if pays_base:
        if was_first_map:
            xp_awarded += settings.MAPER_XP_FIRST_FACT
            inc["first_mapper_count"] = F("first_mapper_count") + 1
            # Daily soft cap: over the cap, accept the vote but suppress the
            # first-mapper bonus (NOT a 4xx) to blunt city-grid farming (§7.3).
            over_cap = (
                _first_touched_pub_count_today(account, now) > settings.AMENITY_MAX_PUBS_PER_DAY
            )
            if not over_cap:
                xp_awarded += settings.MAPER_XP_FIRST_MAPPER_BONUS
        else:
            xp_awarded += settings.MAPER_XP_CONFIRM

        inc["amenity_votes_count"] = F("amenity_votes_count") + 1

    # Completion marker: once the account has live answers for every active row,
    # unlock "Pořádkumil" and bump the completed-pub counter exactly once. The XP
    # bonus is paid only when this same write also paid fresh base XP; that keeps
    # legacy/revote repairs from showing fake +XP while still unlocking the badge.
    if _account_completed_pub(account, pub_identity_key, active_keys):
        _completion, first_completion = AccountPubCompletion.objects.get_or_create(
            account=account,
            pub_identity_key=pub_identity_key,
            defaults={"cache_key": cache_key},
        )
        if first_completion:
            inc["completed_pubs_count"] = F("completed_pubs_count") + 1
            if pays_base:
                xp_awarded += settings.MAPER_XP_PUB_COMPLETE_BONUS

    if is_new_pub_for_account:
        inc["mapped_pubs_count"] = F("mapped_pubs_count") + 1

    # Mirror the XP onto the vote row for observability (the durable gate is the
    # ledger, NOT this field — a deleted row no longer matters).
    if pays_base and xp_awarded > 0:
        vote.awarded_xp = xp_awarded
        vote.save(update_fields=["awarded_xp"])

    if xp_awarded > 0:
        inc["mapper_xp"] = F("mapper_xp") + xp_awarded

    if inc:
        stats, _ = AccountUsageStats.objects.get_or_create(account=account)
        AccountUsageStats.objects.filter(pk=stats.pk).update(**inc)

    return xp_awarded


class PubAmenityKindsView(APIView):
    """
    GET /v1/pub-amenities/kinds → the server-driven amenity taxonomy.

    Public (AllowAny, like PubsNearView) and cacheable: the client GETs this to
    render the mapping sheet. Only active kinds are returned, ordered by
    (rank, key). ``version`` is the full ISO-8601 max(updated_at) across active
    kinds so two same-day edits produce distinct versions. Throttled per-IP
    (scope "amenity_kinds").
    """

    # Truly public: no auth class at all (like PubsNearView), so a stale/invalid
    # bearer can never 401 this read — the taxonomy never needs an account.
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "amenity_kinds"

    def get(self, request: Request) -> Response:
        try:
            kinds = list(AmenityKind.objects.filter(active=True).order_by("rank", "key"))
            version = (
                max(k.updated_at for k in kinds).isoformat()
                if kinds
                else dj_timezone.now().isoformat()
            )
            items = PubAmenityKindSerializer(kinds, many=True).data
        except Exception as exc:  # noqa: BLE001
            logger.error("pub-amenities/kinds: unexpected error: %s", exc, exc_info=True)
            return _internal_error()
        return Response({"kinds": items, "version": version}, status=status.HTTP_200_OK)


class PubAmenityVoteView(APIView):
    """
    PUT    /v1/pub-amenities/votes                          → upsert votes (per-amenity LWW)
    GET    /v1/pub-amenities/votes                          → list the account's own votes
    DELETE /v1/pub-amenities/votes/<cache_key>/<amenity_key> → idempotent retract

    Two-way sync of a user's PUBLIC per-(pub, amenity) yes/no votes, each keyed
    by the geohash-8 ``cache_key`` computed server-side. The body is a
    ``{"votes": [...]}`` array (one row per amenity — §4.2); conflict resolution
    is LAST-WRITE-WINS on each row's ``client_updated_at`` so a stale push of one
    amenity can never clobber another. A ``value`` of null is an explicit
    retraction. On every write the (cache_key, amenity_key) aggregate is
    recomputed synchronously under a row lock. Throttled per-IP (scope
    "pub_amenities").
    """

    authentication_classes = [AccountTokenAuthentication]
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pub_amenities"

    def get(self, request: Request) -> Response:
        try:
            votes = PubAmenityVote.objects.filter(account=request.user)
            tombstones = PubAmenityVoteTombstone.objects.filter(account=request.user)
            items = [_amenity_vote_item(vote) for vote in votes]
            items.extend(
                {
                    "cache_key": tombstone.cache_key,
                    "pub_identity_key": tombstone.pub_identity_key,
                    "name": tombstone.name,
                    "amenity_key": tombstone.amenity_key,
                    "value": None,
                    "client_updated_at": tombstone.client_updated_at.isoformat(),
                }
                for tombstone in tombstones
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-amenities/votes: unexpected error listing votes: %s", exc, exc_info=True
            )
            return _internal_error()
        return Response({"votes": items}, status=status.HTTP_200_OK)

    def put(self, request: Request) -> Response:
        serializer = PubAmenityVotesRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        # A null-only batch is pure retraction (privacy-preserving), so it and
        # the DELETE endpoint bypass the consent gate; any real vote gates it.
        if any(row.get("value") is not None for row in serializer.validated_data["votes"]):
            precondition = ugc_consent_precondition(request)
            if precondition is not None:
                return precondition

        try:
            active_keys = _active_amenity_keys()
            results = [
                self._apply_one(request.user, row, active_keys)
                for row in serializer.validated_data["votes"]
            ]
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-amenities/votes: unexpected error saving votes: %s", exc, exc_info=True
            )
            return _internal_error()

        # mapper: fresh Mapér snapshot is returned ONCE at the envelope level so
        # Profile updates without a second GET. Re-read the durable XP from
        # AccountUsageStats AFTER all rows applied (F()-increments are committed).
        stats = AccountUsageStats.objects.filter(account=request.user).first()
        counters = _mapper_counters(stats) if stats is not None else None
        mapper = maper_snapshot(stats.mapper_xp if stats is not None else 0, counters=counters)
        return Response({"results": results, "mapper": mapper}, status=status.HTTP_200_OK)

    def _apply_one(self, account: Account, data: dict, active_keys: set[str]) -> dict:
        """Apply one amenity vote row and return its result object.

        Each row runs in its own atomic block so one stale/ignored row does not
        roll back its siblings. A deadlock reruns only this row's transaction;
        rows already committed by this request are never written twice, and a
        client replaying a half-saved batch meets them as LWW-stale rows that
        pay no XP. ``cache_key`` is derived from lat/lng; lat/lng are never
        logged or echoed.
        """
        amenity_key = data["amenity_key"]
        identity = _resolve_pub_input(data)
        cache_key = identity.cache_key
        data = {
            **data,
            "name": identity.name,
            "lat": identity.lat,
            "lng": identity.lng,
            "city": identity.city,
            "external_id": identity.external_id,
        }
        pub_identity_key = _pub_identity_key(cache_key, identity.name)
        client_updated_at = bounded_client_time(data["client_updated_at"])
        # The wire sends explicit null as a retraction.
        value = data.get("value")

        # Unknown/inactive key → ignore (NOT 400): additive forward-compat so an
        # old server tolerates a newer client's key without breaking its queue.
        if amenity_key not in active_keys:
            return {
                "applied": False,
                "ignored_unknown_amenity": True,
                "deleted": False,
                "was_first_map": False,
                "xp_awarded": 0,  # an ignored unknown key never pays XP
                "vote": None,
                "aggregate": None,
            }

        def write() -> dict:
            # Account first, like client events and drinks. PostgreSQL checks
            # the deferred Account FKs of the inserts below at COMMIT; without
            # this lock that COMMIT waited for a client event holding the
            # Account while the event waited for the AccountUsageStats row this
            # transaction had already updated, and PostgreSQL aborted one.
            Account.objects.select_for_update().filter(pk=account.pk).first()
            existing = (
                PubAmenityVote.objects.select_for_update()
                .filter(account=account, pub_identity_key=pub_identity_key, amenity_key=amenity_key)
                .first()
            )
            tombstone = (
                PubAmenityVoteTombstone.objects.select_for_update()
                .filter(account=account, pub_identity_key=pub_identity_key, amenity_key=amenity_key)
                .first()
            )

            # Geohash-8 collision guard: if the stored vote's name does not match
            # the new one, this is a logged collision signal; v1 keeps writing
            # (the read path's names_match guard protects consumers). §2.6.
            new_name = data.get("name") or ""
            if (
                existing is not None
                and new_name
                and existing.name
                and not names_match(new_name, existing.name)
            ):
                logger.info(
                    "pub-amenities/votes: geohash-8 name collision for %s/%s",
                    cache_key,
                    amenity_key,
                )

            # Last-write-wins per amenity: a stale push (<= stored timestamp) is
            # ignored → applied: false, return the current aggregate.
            if existing is not None and existing.client_updated_at >= client_updated_at:
                agg = PubAmenity.objects.filter(
                    pub_identity_key=pub_identity_key, amenity_key=amenity_key
                ).first()
                return {
                    "applied": False,
                    "ignored_unknown_amenity": False,
                    "deleted": False,
                    "was_first_map": False,
                    "xp_awarded": 0,  # a stale (LWW-rejected) write pays nothing
                    "vote": _vote_minimal(existing),
                    "aggregate": (
                        _amenity_aggregate_item(agg, my_value=existing.value)
                        if agg is not None
                        else None
                    ),
                }

            # A newer/equal durable retraction wins even when the live vote row is
            # gone, preventing stale offline upserts from resurrecting a cleared
            # answer.
            if tombstone is not None and tombstone.client_updated_at >= client_updated_at:
                agg = PubAmenity.objects.filter(
                    pub_identity_key=pub_identity_key, amenity_key=amenity_key
                ).first()
                return {
                    "applied": False,
                    "ignored_unknown_amenity": False,
                    "deleted": False,
                    "was_first_map": False,
                    "xp_awarded": 0,
                    "vote": None,
                    "aggregate": (
                        _amenity_aggregate_item(agg, my_value=None) if agg is not None else None
                    ),
                }

            # value: null → explicit retraction (delete the user's row),
            # guarded by the same LWW timestamp above.
            if value is None:
                deleted = existing is not None
                if existing is not None:
                    existing.delete()
                PubAmenityVoteTombstone.objects.update_or_create(
                    account=account,
                    cache_key=cache_key,
                    pub_identity_key=pub_identity_key,
                    amenity_key=amenity_key,
                    defaults={
                        "name": new_name,
                        "client_updated_at": client_updated_at,
                    },
                )
                agg = None
                if (
                    deleted
                    or PubAmenity.objects.filter(
                        pub_identity_key=pub_identity_key, amenity_key=amenity_key
                    ).exists()
                ):
                    agg, _ = _recompute_amenity_aggregate(
                        cache_key,
                        pub_identity_key,
                        amenity_key,
                        account,
                        data,
                    )
                return {
                    "applied": True,
                    "ignored_unknown_amenity": False,
                    "deleted": deleted,
                    "was_first_map": False,
                    "xp_awarded": 0,  # retraction never pays (and never claws back)
                    "vote": None,
                    "aggregate": (
                        _amenity_aggregate_item(agg, my_value=None) if agg is not None else None
                    ),
                }

            # XP idempotency gate is the DURABLE AmenityXpLedger / AccountPubCompletion
            # marker (checked inside _award_mapper_xp), NOT the vote row — a
            # retraction hard-deletes the row, so a per-row gate would re-farm on
            # revote (§7.3).
            # Upsert the user's own vote row (unique per account). update_or_create
            # is IntegrityError-safe for two concurrent first voters: one inserts,
            # the other updates the same unique row.
            vote, _ = PubAmenityVote.objects.update_or_create(
                account=account,
                pub_identity_key=pub_identity_key,
                amenity_key=amenity_key,
                defaults={
                    "cache_key": cache_key,
                    "name": new_name,
                    "lat": data["lat"],
                    "lng": data["lng"],
                    "city": data.get("city") or "",
                    "external_id": data.get("external_id") or "",
                    "value": value,
                    "client_updated_at": client_updated_at,
                    "taxonomy_version": data.get("taxonomy_version"),
                },
            )
            if tombstone is not None:
                tombstone.delete()
            agg, was_first_map = _recompute_amenity_aggregate(
                cache_key, pub_identity_key, amenity_key, account, data
            )
            # Award server-authoritative XP + bump counters in the SAME transaction
            # (F()-increments, never a read-modify-write on the hot Account row).
            xp_awarded = _award_mapper_xp(
                account=account,
                cache_key=cache_key,
                pub_identity_key=pub_identity_key,
                amenity_key=amenity_key,
                vote=vote,
                was_first_map=was_first_map,
                active_keys=active_keys,
                now=dj_timezone.now(),
            )
            record_xp_event(
                account.pk,
                reason=XpEvent.Reason.MAPPING,
                amount=xp_awarded,
                cache_key=cache_key,
                pub_name=new_name,
            )
            # Re-read so the echoed client_updated_at is the DB-normalised UTC
            # value, matching the GET restore path / _rating_item exactly.
            vote.refresh_from_db(fields=["client_updated_at", "value"])

            return {
                "applied": True,
                "ignored_unknown_amenity": False,
                "deleted": False,
                # was_first_map is an AGGREGATE fact (this write created the row);
                # the first-mapper XP bonus rides on it (subject to the daily cap).
                "was_first_map": was_first_map,
                # The authoritative per-vote award for the optimistic toast (§7.1).
                "xp_awarded": xp_awarded,
                # Echo the persisted row (client_updated_at normalised to UTC, like
                # the GET restore path and _rating_item), not the raw request offset.
                "vote": _vote_minimal(vote),
                "aggregate": _amenity_aggregate_item(agg, my_value=value),
            }

        return _atomic_with_deadlock_retry(write)

    def delete(self, request: Request, cache_key: str, amenity_key: str) -> Response:
        # Idempotent delete scoped to the account, filtering only by (account,
        # cache_key, amenity_key) with NO AmenityKind existence check, so a vote
        # for a since-deactivated kind can always be cleared. Recompute the
        # aggregate so the public truth reflects the removal.
        try:
            with transaction.atomic():
                # Same Account-first order as PUT: the tombstone's deferred FK
                # check at COMMIT must not wait for a PUT that holds the Account
                # and waits for this vote row.
                Account.objects.select_for_update().filter(pk=request.user.pk).first()
                existing = (
                    PubAmenityVote.objects.select_for_update()
                    .filter(account=request.user, cache_key=cache_key, amenity_key=amenity_key)
                    .first()
                )
                deleted = existing is not None
                if existing is not None:
                    tombstone_at = dj_timezone.now()
                    data = {
                        "name": existing.name,
                        "lat": existing.lat,
                        "lng": existing.lng,
                        "city": existing.city,
                        "external_id": existing.external_id,
                    }
                    existing.delete()
                    PubAmenityVoteTombstone.objects.update_or_create(
                        account=request.user,
                        cache_key=cache_key,
                        pub_identity_key=existing.pub_identity_key,
                        amenity_key=amenity_key,
                        defaults={
                            "name": existing.name,
                            "client_updated_at": tombstone_at,
                        },
                    )
                    # Only recompute if the aggregate row exists (it should).
                    if PubAmenity.objects.filter(
                        pub_identity_key=existing.pub_identity_key, amenity_key=amenity_key
                    ).exists():
                        _recompute_amenity_aggregate(
                            cache_key, existing.pub_identity_key, amenity_key, request.user, data
                        )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-amenities/votes: unexpected error deleting vote %s/%s: %s",
                cache_key,
                amenity_key,
                exc,
                exc_info=True,
            )
            return _internal_error()
        return Response({"deleted": deleted}, status=status.HTTP_200_OK)


def _vote_minimal(vote: PubAmenityVote) -> dict:
    """The minimal {amenity_key, value, client_updated_at} echoed on a PUT result."""
    return {
        "cache_key": vote.cache_key,
        "pub_identity_key": vote.pub_identity_key,
        "name": vote.name,
        "amenity_key": vote.amenity_key,
        "value": vote.value,
        "client_updated_at": vote.client_updated_at.isoformat(),
    }


def _optional_amenity_account(request: Request) -> Account | None:
    """Best-effort bearer → Account for the public amenity read.

    The read is truly AllowAny (authentication_classes=[]) so a stale/invalid
    token can never 401 it (§4.4, like PubsNearView). We still want ``my_value``
    for a valid token, so we resolve the account out-of-band and SWALLOW any
    AuthenticationFailed — a bad token simply degrades to an anonymous read.
    """
    try:
        result = AccountTokenAuthentication().authenticate(request)
    except AuthenticationFailed:
        return None
    if result is None:
        return None
    account, _raw_token = result
    return account if isinstance(account, Account) else None


class PubAmenityReadView(APIView):
    """
    GET /v1/pub-amenities?cache_keys=<k1>,<k2>...&name=<pub name>

    Public, cheap, local-DB-only aggregate read (the sheet/read path). Served
    from PubAmenity with its OWN short TTL, deliberately NOT bolted onto the
    local-only ``/pubs/near`` lookup (§4.4). Each row is gated against the
    requesting client's pub ``name`` via names_match (§2.6): a mismatch treats
    the row as unmapped rather than leaking a neighbouring business's votes.
    Only active kinds are returned; completeness uses the active denominator and
    is clamped to [0, 1] so a pub never shows >100%. ``my_value`` is populated
    only for authenticated callers. Throttled per-IP (scope "amenity_reads").
    """

    # Truly public (like PubsNearView): no auth class, so a stale token can never
    # 401 this read. ``my_value`` is resolved best-effort via the optional bearer
    # lookup below, which degrades a bad token to an anonymous read.
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "amenity_reads"

    def get(self, request: Request) -> Response:
        serializer = PubAmenityReadQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        request_name = serializer.validated_data.get("name") or ""
        raw_keys = serializer.validated_data["cache_keys"]
        # Comma-split, strip, dedup (preserve order), cap to AMENITY_READ_MAX_KEYS.
        seen: set[str] = set()
        cache_keys: list[str] = []
        for k in raw_keys.split(","):
            k = k.strip()
            if k and k not in seen:
                seen.add(k)
                cache_keys.append(k)
            if len(cache_keys) >= settings.AMENITY_READ_MAX_KEYS:
                break

        # AllowAny + authentication_classes=[] means request.user is anonymous;
        # resolve my_value best-effort (a bad token degrades to anonymous, no 401).
        account = _optional_amenity_account(request)

        try:
            active_keys = _active_amenity_keys()
            total_kinds = len(active_keys)
            resolved_identities = resolve_pub_identities(
                [
                    {
                        "cache_key": cache_key,
                        "name": request_name,
                    }
                    for cache_key in cache_keys
                ]
            )
            resolved_by_requested_key = dict(zip(cache_keys, resolved_identities, strict=True))

            # My own live votes for these cells, so my_value comes from ONE query.
            my_votes: dict[tuple[str, str], str] = {}
            if account is not None and cache_keys:
                for v in PubAmenityVote.objects.filter(
                    account=account, cache_key__in=cache_keys
                ).values_list("pub_identity_key", "amenity_key", "value"):
                    my_votes[(v[0], v[1])] = v[2]

            aggregates = (
                PubAmenity.objects.filter(cache_key__in=cache_keys)
                if cache_keys
                else PubAmenity.objects.none()
            )
            by_cache: dict[str, list[PubAmenity]] = {}
            for agg in aggregates:
                # names_match collision guard (§2.6). When the caller sent a
                # name, a row can only be served if it carries a name that
                # matches: a stored EMPTY name can't be verified against the
                # request, so drop it rather than leak it to any business sharing
                # the ~38m geohash-8 cell. (The write path requires a non-blank
                # name, so guardless aggregates can no longer be created; this
                # also defends any legacy empty-name rows.)
                if request_name and (not agg.name or not names_match(request_name, agg.name)):
                    continue
                # Only active kinds are surfaced (deactivated kinds excluded).
                if agg.amenity_key not in active_keys:
                    continue
                by_cache.setdefault(agg.cache_key, []).append(agg)

            pubs = []
            for cache_key in cache_keys:
                identity = resolved_by_requested_key[cache_key]
                if identity.canonical_id is not None:
                    alias_identity_keys = [
                        f"{alias_cache_key}::{alias_name_key}"
                        for alias_cache_key, alias_name_key in identity.aliases
                    ]
                    latest: dict[tuple[int, str], tuple[object, bool, str | None]] = {}
                    for vote in PubAmenityVote.objects.filter(
                        pub_identity_key__in=alias_identity_keys,
                        amenity_key__in=active_keys,
                    ).only(
                        "account_id",
                        "amenity_key",
                        "value",
                        "client_updated_at",
                    ):
                        event_key = (vote.account_id, vote.amenity_key)
                        candidate = (
                            vote.client_updated_at,
                            False,
                            vote.value,
                        )
                        current = latest.get(event_key)
                        if current is None or candidate[:2] > current[:2]:
                            latest[event_key] = candidate
                    for tombstone in PubAmenityVoteTombstone.objects.filter(
                        pub_identity_key__in=alias_identity_keys,
                        amenity_key__in=active_keys,
                    ).only(
                        "account_id",
                        "amenity_key",
                        "client_updated_at",
                    ):
                        event_key = (tombstone.account_id, tombstone.amenity_key)
                        current = latest.get(event_key)
                        candidate = (tombstone.client_updated_at, True, None)
                        if current is None or candidate[:2] >= current[:2]:
                            latest[event_key] = candidate

                    amenities = []
                    mapper_count = 0
                    for amenity_key in sorted(active_keys):
                        values = [
                            value
                            for (account_id, key), (_, _, value) in latest.items()
                            if key == amenity_key and value is not None
                        ]
                        if not values:
                            continue
                        yes_count = values.count(PubAmenityVote.Value.YES)
                        no_count = values.count(PubAmenityVote.Value.NO)
                        distinct_voter_count = yes_count + no_count
                        mapper_count = max(mapper_count, distinct_voter_count)
                        amenity_status, confidence = _amenity_status(
                            yes_count,
                            no_count,
                        )
                        my_value = None
                        if account is not None:
                            my_event = latest.get((account.pk, amenity_key))
                            my_value = my_event[2] if my_event is not None else None
                        amenities.append(
                            {
                                "amenity_key": amenity_key,
                                "yes_count": yes_count,
                                "no_count": no_count,
                                "distinct_voter_count": distinct_voter_count,
                                "status": amenity_status,
                                "confidence": round(confidence, 2),
                                "my_value": my_value,
                            }
                        )
                    mapped_count = sum(
                        1 for amenity in amenities if amenity["status"] != PubAmenity.Status.UNKNOWN
                    )
                    pct = (mapped_count / total_kinds) if total_kinds else 0.0
                    pubs.append(
                        {
                            "cache_key": identity.cache_key,
                            "mapper_count": mapper_count,
                            "completeness": {
                                "mapped_count": mapped_count,
                                "total_kinds": total_kinds,
                                "pct": round(max(0.0, min(1.0, pct)), 4),
                            },
                            "amenities": amenities,
                        }
                    )
                    continue
                rows = by_cache.get(cache_key, [])
                mapper_count = max((r.distinct_voter_count for r in rows), default=0) if rows else 0
                mapped_count = sum(1 for r in rows if r.status != PubAmenity.Status.UNKNOWN)
                pct = (mapped_count / total_kinds) if total_kinds else 0.0
                pct = max(0.0, min(1.0, pct))  # clamp to [0, 1]
                amenities = [
                    _amenity_aggregate_item(
                        r, my_value=my_votes.get((r.pub_identity_key, r.amenity_key))
                    )
                    for r in rows
                ]
                pubs.append(
                    {
                        "cache_key": cache_key,
                        "mapper_count": mapper_count,
                        "completeness": {
                            "mapped_count": mapped_count,
                            "total_kinds": total_kinds,
                            "pct": round(pct, 4),
                        },
                        "amenities": amenities,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "pub-amenities: unexpected error reading aggregates: %s", exc, exc_info=True
            )
            return _internal_error()

        return Response({"pubs": pubs}, status=status.HTTP_200_OK)
