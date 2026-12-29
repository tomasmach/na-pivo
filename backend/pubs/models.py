"""
Data models for the na-pivo pub-hours enrichment service.
"""

import hashlib
import hmac
import os
import secrets
import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower, Now
from django.utils import timezone
from django.utils.translation import gettext_lazy

from pubs.display import account_label, clip, czech_day, czech_moment, with_city
from pubs.enrichment.matcher import geohash8
from pubs.identity import normalize_pub_name


def party_game_seed(join_code: str, catalog_key: str) -> int:
    """Return the shared 31-bit FNV-1a deal seed used by released clients."""

    seed = 2_166_136_261
    for byte in f"{join_code.upper()}:{catalog_key}".encode("ascii"):
        seed = ((seed ^ byte) * 16_777_619) & 0xFFFF_FFFF
    return (seed & 0x7FFF_FFFF) or 1


class PubHours(models.Model):
    """
    Cached opening-hours data for a pub identified by a geohash-8 cache key.

    cache_key is a geohash at precision 8 (~38 m cell) derived from (lat, lng).
    This lets nearby requests for the same physical location reuse a single row
    without requiring exact coordinate equality.
    """

    class Status(models.TextChoices):
        OK = "ok", "OK"
        UNKNOWN = "unknown", "Neznámá"
        PENDING = "pending", "Čeká"
        ERROR = "error", "Chyba"

    # ---------- identity ----------
    cache_key = models.CharField(
        max_length=12,
        unique=True,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — ~38 m precision.",
        verbose_name="Klíč místa (technické)",
    )
    name = models.CharField(max_length=255, verbose_name="Název")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.CharField(max_length=128, blank=True, verbose_name="Město")

    # ---------- enrichment result ----------
    # TextField (not CharField(512)): a heavily multi-segmented openingHoursSpecification
    # can normalise to an OSM string well over 512 chars. On Postgres a varchar(512)
    # overflow raises DataError on the unguarded write in cache._enrich_sync, which
    # bubbles to a batch-wide HTTP 500 (SQLite silently truncates, masking it in tests).
    # TextField is unbounded, removing the failure mode entirely.
    opening_hours_raw = models.TextField(
        blank=True,
        null=True,
        help_text="OSM opening_hours grammar string, e.g. 'Mo-Fr 10:00-22:00; Sa 11:00-20:00'.",
        verbose_name="Otevírací doba (zápis OSM)",
    )
    source = models.CharField(
        max_length=64,
        default="firmy",
        help_text="Data source identifier, e.g. 'firmy'.",
        verbose_name="Zdroj",
    )
    source_ref = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        help_text="Firmy.cz firmId of the matched business listing.",
        verbose_name="ID ve Firmy.cz (technické)",
    )
    confidence = models.FloatField(
        null=True,
        blank=True,
        help_text="Match confidence in [0, 1] — name similarity blended with geo distance.",
        verbose_name="Jistota shody",
    )
    rating_value = models.FloatField(
        null=True,
        blank=True,
        help_text="Public star rating from the source listing, e.g. 4.1.",
        verbose_name="Hodnocení",
    )
    rating_count = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Number of public user ratings behind rating_value.",
        verbose_name="Počet hodnocení",
    )
    rating_label = models.CharField(
        max_length=64,
        blank=True,
        null=True,
        help_text="Human rating label from the source listing, e.g. 'Velmi dobré'.",
        verbose_name="Slovní hodnocení",
    )
    has_garden = models.BooleanField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Whether the source listing explicitly marks a beer garden/outdoor seating.",
        verbose_name="Zahrádka",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
        verbose_name="Stav",
    )
    error = models.TextField(blank=True, null=True, verbose_name="Chyba")

    # ---------- venue classification ----------
    # Whether this place serves draft beer, derived from the Firmy.cz categories
    # / tags by pubs.enrichment.venue.classify_venue. Indexed because the read
    # path and future filtering query by it. 'unknown' is the safe default for
    # a row that has never been classified (e.g. a no-match or pre-migration row).
    class VenueKind(models.TextChoices):
        PUB = "pub", "Hospoda"
        MAYBE = "maybe", "Možná hospoda"
        NOT_PUB = "not_pub", "Není hospoda"
        UNKNOWN = "unknown", "Neznámé"

    venue_kind = models.CharField(
        max_length=16,
        choices=VenueKind.choices,
        default=VenueKind.UNKNOWN,
        db_index=True,
        help_text="Draft-beer classification derived from Firmy.cz categories/tags.",
        verbose_name="Typ podniku",
    )
    venue_categories = models.JSONField(
        default=list,
        blank=True,
        help_text="Firmy.cz category names the classification was derived from.",
        verbose_name="Kategorie",
    )
    venue_tags = models.JSONField(
        default=list,
        blank=True,
        help_text="Firmy.cz tag slugs used for lightweight pub metadata such as garden.",
        verbose_name="Štítky",
    )

    # ---------- timestamps ----------
    fetched_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the Firmy.cz fetch completed (None = never fetched).",
        verbose_name="Staženo",
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "otevírací doba"
        verbose_name_plural = "otevírací doby"
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return self.name or "Hospoda bez názvu"


class PubDirectory(models.Model):
    """Imported country-wide pub directory, separate from user-owned data."""

    class DiscoveryKind(models.TextChoices):
        PUB = "pub", "Pub"
        SEASONAL_STAND = "seasonal_stand", "Seasonal stand"
        CAMPSITE = "campsite", "Campsite"
        SPORTS_VENUE = "sports_venue", "Sports venue"

    name = models.CharField(max_length=255)
    name_key = models.CharField(max_length=255)
    lat = models.FloatField()
    lng = models.FloatField()
    cache_key = models.CharField(max_length=12, db_index=True)
    city = models.CharField(max_length=128, blank=True)
    country = models.CharField(max_length=2, db_index=True)
    venue_kind = models.CharField(
        max_length=16,
        choices=PubHours.VenueKind.choices,
        default=PubHours.VenueKind.UNKNOWN,
        db_index=True,
    )
    discovery_kind = models.CharField(
        max_length=24,
        choices=DiscoveryKind.choices,
        default=DiscoveryKind.PUB,
        db_index=True,
        help_text="Primary pub or one of the reviewed opt-in discovery categories.",
    )
    has_beer_signal = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Reviewed source has an explicit draft-beer, beer, bar, or pub signal.",
    )
    source = models.CharField(max_length=32)
    active = models.BooleanField(default=True)
    refreshed_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "name_key"], name="unique_pub_directory_identity"
            )
        ]
        indexes = [models.Index(fields=["lat", "lng"])]
        verbose_name = "Pub Directory Entry"
        verbose_name_plural = "Pub Directory Entries"

    def __str__(self) -> str:
        return f"{self.name} [{self.cache_key}]"

    def save(self, *args, **kwargs) -> None:
        """Keep derived identity fields aligned for non-import writes."""
        self.name_key = normalize_pub_name(self.name)
        self.cache_key = geohash8(self.lat, self.lng)
        super().save(*args, **kwargs)


class PubGooglePlace(models.Model):
    """
    Google Place ID lookup for a pub identity (geohash-8 cell + normalized name).

    Populated by the `import_google_place_ids` management command from an
    offline Places API matching run. Served additively on /v1/pubs/near so
    released mobile builds can deep-link straight to the Google Maps place
    card instead of bare coordinates. Place IDs are exempt from Google's
    caching restrictions and may be stored indefinitely.
    """

    cache_key = models.CharField(max_length=12, db_index=True)
    name_key = models.CharField(max_length=255)
    google_place_id = models.CharField(max_length=256)
    matched_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "name_key"],
                name="unique_pub_google_place_identity",
            )
        ]
        verbose_name = "Pub Google Place"
        verbose_name_plural = "Pub Google Places"

    def __str__(self) -> str:
        return f"{self.name_key} [{self.cache_key}] -> {self.google_place_id}"


class CanonicalPub(models.Model):
    """One user-facing pub that can represent multiple retained source rows."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, verbose_name="Veřejné ID (technické)")
    cache_key = models.CharField(max_length=12, db_index=True, verbose_name="Klíč místa (technické)")
    name = models.CharField(max_length=255, verbose_name="Název")
    name_key = models.CharField(max_length=255, verbose_name="Normalizovaný název (technické)")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.CharField(max_length=128, blank=True, default="", verbose_name="Město")
    country = models.CharField(max_length=2, blank=True, default="", db_index=True, verbose_name="Země")
    external_id = models.CharField(max_length=256, blank=True, default="", verbose_name="ID u poskytovatele mapy (technické)")
    active = models.BooleanField(default=True, db_index=True, verbose_name="Aktivní")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "name_key"],
                name="unique_canonical_pub_identity",
            )
        ]
        verbose_name = "hospoda"
        verbose_name_plural = "hospody"

    def save(self, *args, **kwargs) -> None:
        self.name_key = normalize_pub_name(self.name)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return with_city(self.name, self.city)


class PubAlias(models.Model):
    """A retained historical pub identity routed to one canonical pub."""

    canonical_pub = models.ForeignKey(
        CanonicalPub,
        on_delete=models.PROTECT,
        related_name="aliases",
        verbose_name="Hospoda",
    )
    cache_key = models.CharField(max_length=12, db_index=True, verbose_name="Klíč místa (technické)")
    name = models.CharField(max_length=255, verbose_name="Název")
    name_key = models.CharField(max_length=255, verbose_name="Normalizovaný název (technické)")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    is_primary = models.BooleanField(default=False, verbose_name="Hlavní")
    active = models.BooleanField(default=True, db_index=True, verbose_name="Aktivní")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "name_key"],
                name="unique_pub_alias_identity",
            ),
            models.UniqueConstraint(
                fields=["canonical_pub"],
                condition=Q(is_primary=True, active=True),
                name="unique_active_primary_pub_alias",
            ),
        ]
        indexes = [
            models.Index(
                fields=["cache_key", "active"],
                name="pubalias_cache_active_idx",
            )
        ]
        verbose_name = "alias hospody"
        verbose_name_plural = "aliasy hospod"

    def save(self, *args, **kwargs) -> None:
        self.name_key = normalize_pub_name(self.name)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.name} → {self.canonical_pub.name}"


class PubMergeAudit(models.Model):
    """Append-only record of a reversible, non-destructive pub merge."""

    canonical_pub = models.ForeignKey(
        CanonicalPub,
        on_delete=models.PROTECT,
        related_name="merge_audits",
        verbose_name="Hospoda",
    )
    source_cache_key = models.CharField(max_length=12, verbose_name="Klíč sloučeného místa (technické)")
    source_name = models.CharField(max_length=255, verbose_name="Sloučená hospoda")
    target_cache_key = models.CharField(max_length=12, verbose_name="Klíč cílového místa (technické)")
    target_name = models.CharField(max_length=255, verbose_name="Cílová hospoda")
    actor = models.CharField(max_length=128, verbose_name="Provedl")
    reason = models.TextField(verbose_name="Důvod")
    affected_rows = models.JSONField(default=dict, verbose_name="Přepojené záznamy")
    deactivated_directory_ids = models.JSONField(default=list, verbose_name="Vypnuté záznamy adresáře (technické)")
    deactivated_user_added_ids = models.JSONField(default=list, verbose_name="Vypnuté přidané hospody (technické)")
    reverted_at = models.DateTimeField(null=True, blank=True, verbose_name="Vráceno")
    reverted_by = models.CharField(max_length=128, blank=True, default="", verbose_name="Vrátil")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "sloučení hospod"
        verbose_name_plural = "sloučení hospod"

    def __str__(self) -> str:
        return f"{self.source_name} → {self.target_name}"


class EnrichTask(models.Model):
    """
    A queued enrichment job for a pub that could not be enriched synchronously.

    The management command `refresh_hours` processes these rows respecting
    FIRMY_MIN_INTERVAL_SEC and FIRMY_DAILY_CAP settings.
    """

    # ---------- identity ----------
    cache_key = models.CharField(
        max_length=12,
        unique=True,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — matches PubHours.cache_key.",
        verbose_name="Klíč místa (technické)",
    )
    name = models.CharField(max_length=255, verbose_name="Název")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.CharField(
        max_length=128,
        blank=True,
        null=True,
        help_text="Optional city hint passed by the mobile app.",
        verbose_name="Město",
    )

    # ---------- retry bookkeeping ----------
    attempts = models.PositiveIntegerField(default=0, verbose_name="Pokusy")
    max_attempts = models.PositiveIntegerField(default=3, verbose_name="Max. pokusů")
    done = models.BooleanField(
        default=False,
        db_index=True,
        help_text="True once the task has been processed successfully (or max_attempts exceeded).",
        verbose_name="Hotovo",
    )
    error = models.TextField(blank=True, null=True, verbose_name="Chyba")

    # ---------- timestamps ----------
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    last_attempt_at = models.DateTimeField(null=True, blank=True, verbose_name="Poslední pokus")

    class Meta:
        verbose_name = "úloha obohacení"
        verbose_name_plural = "obohacování"
        ordering = ["created_at"]

    def __str__(self) -> str:
        return with_city(self.name, self.city)


def generate_account_token() -> str:
    """Return a fresh opaque bearer secret for a new Account.

    32 bytes of CSPRNG entropy, URL-safe base64 (~43 chars). This is the
    account's auth secret for future authenticated calls; it is generated
    server-side and never derived from anything the client controls.
    """
    return secrets.token_urlsafe(32)


def hash_account_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest used to store / look up an account token.

    Tokens are 256-bit CSPRNG secrets, so a single fast hash (not a slow
    password KDF) is the right choice: brute-forcing the preimage is infeasible,
    and storing only the digest means a database leak never exposes a usable
    bearer token.
    """
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


_ACCOUNT_OPERATION_FINGERPRINT_KEY_INFO = b"na-pivo:operation-fingerprint-key:v1"
# Explicit distinct domains: the NUL byte never appears inside a domain, so
# domain + b"\x00" + 16 raw UUID bytes is an unambiguous canonical encoding.
_ACCOUNT_DELETION_PROOF_HMAC_DOMAIN = b"na-pivo:account-deletion-operation:v2"
_ACCOUNT_MERGE_PROOF_HMAC_DOMAIN = b"na-pivo:account-merge-operation:v2"


def _account_operation_uuid_bytes(account_public_id: uuid.UUID | str) -> bytes:
    """Canonical unambiguous UUID encoding (16 raw bytes); ValueError if invalid."""
    return uuid.UUID(str(account_public_id)).bytes


def _account_operation_fingerprint_key() -> bytes:
    # Derive a fixed-length key so any SECRET_KEY length works with hmac.new.
    return hashlib.sha256(
        _ACCOUNT_OPERATION_FINGERPRINT_KEY_INFO + settings.SECRET_KEY.encode("utf-8")
    ).digest()


def _hmac_account_operation_fingerprint(
    domain: bytes, account_public_id: uuid.UUID | str
) -> str:
    mac = hmac.new(_account_operation_fingerprint_key(), digestmod=hashlib.sha256)
    mac.update(domain)
    mac.update(b"\x00")
    mac.update(_account_operation_uuid_bytes(account_public_id))
    return mac.hexdigest()


def account_deletion_fingerprint(account_public_id: uuid.UUID | str) -> str:
    """One-way account binding for an opaque deletion-operation capability.

    Keyed HMAC-SHA256 bound to ``settings.SECRET_KEY``; this is the only format
    NEW proof rows write. The source is the account's random public UUID, never
    an e-mail/device id, and the API never exposes the digest. Invalid input
    raises ValueError so a malformed id can never create a proof.
    """

    return _hmac_account_operation_fingerprint(
        _ACCOUNT_DELETION_PROOF_HMAC_DOMAIN, account_public_id
    )


def account_merge_fingerprint(account_public_id: uuid.UUID | str) -> str:
    """Keyed one-way account binding for a credential-merge operation."""

    return _hmac_account_operation_fingerprint(
        _ACCOUNT_MERGE_PROOF_HMAC_DOMAIN, account_public_id
    )


def _legacy_account_deletion_fingerprint(account_public_id: uuid.UUID | str) -> str:
    payload = (
        "na-pivo:account-deletion-operation:v1:"
        f"{str(uuid.UUID(str(account_public_id)))}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _legacy_account_merge_fingerprint(account_public_id: uuid.UUID | str) -> str:
    payload = f"na-pivo:account-merge-operation:v1:{str(uuid.UUID(str(account_public_id)))}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _fingerprint_matches_any(stored: object, candidates: list[str]) -> bool:
    if not isinstance(stored, str) or len(stored.strip()) != 64:
        return False
    blob = stored.strip().lower().encode("utf-8")
    # Evaluate every candidate with compare_digest (no short-circuit) so the
    # comparison work is independent of which candidate matches.
    matched = 0
    for candidate in candidates:
        matched |= int(hmac.compare_digest(blob, candidate.encode("utf-8")))
    return bool(matched)


def account_deletion_fingerprint_matches(stored: object, account_public_id: uuid.UUID | str) -> bool:
    """Constant-time match against the keyed AND legacy unkeyed formats.

    Invalid ids or malformed stored values safely match nothing.
    """
    try:
        return _fingerprint_matches_any(
            stored,
            [
                account_deletion_fingerprint(account_public_id),
                _legacy_account_deletion_fingerprint(account_public_id),
            ],
        )
    except (ValueError, TypeError, AttributeError):
        return False


def account_merge_fingerprint_matches(stored: object, account_public_id: uuid.UUID | str) -> bool:
    """Constant-time match against the keyed AND legacy unkeyed formats."""

    try:
        return _fingerprint_matches_any(
            stored,
            [
                account_merge_fingerprint(account_public_id),
                _legacy_account_merge_fingerprint(account_public_id),
            ],
        )
    except (ValueError, TypeError, AttributeError):
        return False


def account_deletion_fingerprint_candidates(account_public_id: uuid.UUID | str) -> list[str]:
    """Both accepted deletion-proof fingerprints, for database __in lookups.

    Empty list on invalid input so a query can never delete anything.
    """
    try:
        return [
            account_deletion_fingerprint(account_public_id),
            _legacy_account_deletion_fingerprint(account_public_id),
        ]
    except (ValueError, TypeError, AttributeError):
        return []


def account_avatar_path(instance, filename: str) -> str:
    """Storage path for an account avatar: one stable file per account.

    Keyed on ``public_id`` (never the PK), and always ``.webp`` because the
    avatar pipeline re-encodes every upload to webp. The path is stable so a
    re-upload OVERWRITES the previous file instead of accumulating orphans; the
    ``?v=<last_seen epoch>`` cache-bust on ``avatar_url`` lets clients bypass a
    stale CDN/browser cache after a change. ``filename`` is ignored on purpose —
    we never trust the client-supplied name or extension.
    """
    return f"avatars/{instance.public_id}.webp"


class Account(models.Model):
    """
    A user account.

    Created automatically the first time a device contacts the backend.
    Sign-in credentials attach to this same row, so downstream per-user data should FK to
    ``Account`` rather than to a credential.

    ``device_id`` is the stable PUBLIC anchor the client owns; the bearer token
    is the server-issued SECRET used to authenticate future calls. Only a SHA-256
    hash of the token is stored (``token_hash``) — the raw token is returned once
    at registration and never persisted, so a DB leak exposes no usable
    credentials.

    Downstream relations: future per-user models must FK to this model's PRIMARY
    KEY — ``account = models.ForeignKey("pubs.Account", on_delete=models.CASCADE)``
    — NOT to ``public_id`` (the externally exposed id, not the PK) and never to
    ``token``. Pick an explicit ``on_delete`` policy so account pruning has
    defined semantics.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "Aktivní"
        # Soft-deleted: logged out + tokens revoked, hard-purged by the
        # purge_deleted_accounts command after the grace window. Signing back in
        # within the window reactivates it.
        PENDING_DELETION = "pending_deletion", "Čeká na smazání"

    class CompassMode(models.TextChoices):
        NEAREST = "nearest", "Nejbližší"
        SURPRISE = "surprise", "Překvapení"

    class PriceCurrency(models.TextChoices):
        CZK = "CZK", "CZK"
        EUR = "EUR", "EUR"

    class SubscriptionTier(models.TextChoices):
        FREE = "free", "Zdarma"
        PLUS = "plus", "Na Pivo+"

    class SubscriptionStatus(models.TextChoices):
        INACTIVE = "inactive", "Neaktivní"
        PENDING_VERIFICATION = "pending_verification", "Čeká na ověření"
        ACTIVE = "active", "Aktivní"
        GRACE_PERIOD = "grace_period", "Ochranná lhůta"
        EXPIRED = "expired", "Vypršelo"

    # ---------- identity ----------
    public_id = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        db_index=True,
        help_text="Stable public account id exposed to the client (not the PK).",
        verbose_name="Veřejné ID (technické)",
    )
    device_id = models.CharField(
        max_length=64,
        unique=True,
        db_index=True,
        help_text="Client-generated UUID persisted on the device; the identity anchor.",
        verbose_name="ID zařízení (technické)",
    )
    token_hash = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
        # LEGACY: bearer tokens now live in the AuthToken table (multi-device,
        # revocable). This column is kept (nullable) only so existing rows survive
        # the migration; new accounts leave it NULL. unique=True still allows many
        # NULLs on both sqlite and Postgres. No db_index — see AuthToken.token_hash.
        help_text="DEPRECATED — superseded by AuthToken. SHA-256 digest of the "
        "legacy single bearer token; nullable, kept for backwards compatibility.",
        verbose_name="Hash tokenu (technické)",
    )
    deletion_epoch = models.BigIntegerField(
        default=0,
        help_text=(
            "Server-only generation for account-deletion authorization. "
            "Credential auth advances it so already-issued sessions cannot "
            "commit a delayed DELETE after reactivation.",
        ),
        verbose_name="Generace mazání (technické)",
    )

    # ---------- preferences ----------
    locale = models.CharField(
        max_length=8,
        blank=True,
        default="",
        help_text=(
            "Last known app language ('cs' or 'en'). Empty means unknown, which "
            "renders Czech. Used out of request context (push, e-mail, cron).",
        ),
        verbose_name="Jazyk",
    )
    hide_pub_names = models.BooleanField(
        default=False,
        help_text="Whether the app should hide pub names behind the reveal interaction.",
        verbose_name="Skrývat názvy hospod",
    )
    compass_mode = models.CharField(
        max_length=16,
        choices=CompassMode.choices,
        default=CompassMode.NEAREST,
        help_text="Preferred compass mode in the mobile app.",
        verbose_name="Režim kompasu",
    )
    max_distance_km = models.FloatField(
        null=True,
        blank=True,
        help_text="Preferred search radius in kilometres; null means unlimited.",
        verbose_name="Max. vzdálenost (km)",
    )
    price_currency = models.CharField(
        max_length=3,
        choices=PriceCurrency.choices,
        default=PriceCurrency.CZK,
        help_text="Preferred currency for displaying counted beer totals.",
        verbose_name="Měna",
    )
    haptic_enabled = models.BooleanField(
        default=True,
        help_text="Whether haptic feedback is enabled in the mobile app.",
        verbose_name="Vibrace",
    )
    sound_enabled = models.BooleanField(
        default=False,
        help_text="Whether counter sounds are enabled in the mobile app.",
        verbose_name="Zvuky",
    )
    hide_closed_pubs = models.BooleanField(
        default=True,
        help_text="Whether known-closed pubs should be hidden in the mobile app.",
        verbose_name="Skrývat zavřené hospody",
    )
    marketing_emails_enabled = models.BooleanField(
        default=False,
        help_text="Whether the user opted in to product/marketing e-mails.",
        verbose_name="Marketingové e-maily",
    )

    # ---------- Výčep sharing defaults (new look) ----------
    # Both default to the most private option. Released clients never send
    # them, so their behavior stays exactly as before.
    class ShareDefault(models.TextChoices):
        FRIENDS = "friends", "Kamarádi"
        PUBLIC = "public", "Všichni"

    class NightAutopublish(models.TextChoices):
        OFF = "off", "Vypnuto"
        FRIENDS = "friends", "Kamarádi"
        PUBLIC = "public", "Všichni"

    share_default = models.CharField(
        max_length=16,
        choices=ShareDefault.choices,
        default=ShareDefault.FRIENDS,
        help_text="Preselected audience for published nights, ratings and photos.",
        verbose_name="Výchozí sdílení",
    )
    night_autopublish = models.CharField(
        max_length=16,
        choices=NightAutopublish.choices,
        default=NightAutopublish.OFF,
        help_text="Whether the app hangs a finished night on the Výčep by itself.",
        verbose_name="Sám zveřejnit večer",
    )

    # ---------- UGC consent proof ----------
    ugc_terms_version = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text="Version of the community-content terms this account accepted; "
        "empty means no acceptance recorded.",
        verbose_name="Verze komunitních pravidel",
    )
    ugc_terms_accepted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the account accepted the community-content terms version "
        "recorded in ugc_terms_version; null means never accepted.",
        verbose_name="Komunitní pravidla přijata",
    )

    # ---------- community quorum trust ----------
    quorum_trusted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this account proved its identity through a channel the "
        "community quorum trusts (verified email consumption, password-reset "
        "proof, or a cryptographically verified Google/Apple sign-in/link). "
        "Stamped once in the same transaction as the proof and never advanced; "
        "null means no proof yet. Server-only: omitted from normal session and "
        "profile payloads, included only in the user's own data export.",
        verbose_name="Identita ověřena",
    )

    # ---------- social / "parta" preferences ----------
    # Ghost mode hides the user's own broadcast: a ghost still keeps their own
    # FriendPubActivity row, but it is never fanned out (no notification, no push)
    # and disappears from other users' active feed immediately. Quiet-hours
    # suppresses friend PUSH (never the in-app notification row) inside a local
    # Europe/Prague hour window that may wrap midnight (start inclusive, end
    # exclusive); the defaults 23..9 mute pushes overnight.
    ghost_mode = models.BooleanField(
        default=False,
        help_text="Hide my broadcast from friends: keep my own activity but skip fanout + feed visibility.",
        verbose_name="Režim ducha",
    )
    share_drinks_with_parta = models.BooleanField(
        default=True,
        help_text="Whether accepted friends can see my live pub presence and automatic drink feed.",
        verbose_name="Sdílí piva s partou",
    )
    table_visible_until = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Short explicit opt-in: until then, people sitting in the same pub "
        "may see this profile in 'Kdo tu sedí s tebou'. Null = hidden.",
        verbose_name="Viditelný u stolu do",
    )
    # Off by default, unlike the drink feed: what a beer cost is a different
    # order of disclosure from how many you had, and nobody opted into it when
    # they joined a parta. Only the Souboj reads it, and only when BOTH sides
    # have it on.
    share_spend_with_parta = models.BooleanField(
        default=False,
        help_text="Whether a Souboj with an accepted friend may compare my total spend.",
        verbose_name="Sdílí útratu s partou",
    )
    quiet_hours_enabled = models.BooleanField(
        default=True,
        help_text="Whether friend pushes are suppressed during the local quiet-hours window.",
        verbose_name="Tiché hodiny",
    )
    quiet_hours_start = models.PositiveSmallIntegerField(
        default=23,
        help_text="Local Europe/Prague hour (0-23) the quiet window starts, inclusive.",
        verbose_name="Tiché hodiny od",
    )
    quiet_hours_end = models.PositiveSmallIntegerField(
        default=9,
        help_text="Local Europe/Prague hour (0-23) the quiet window ends, exclusive.",
        verbose_name="Tiché hodiny do",
    )

    # ---------- beer watch ----------
    # Only a ~500 m grid cell ever reaches the server for this feature.
    beer_watch_lat = models.FloatField(
        null=True, blank=True, help_text="Latitude of the beer-watch grid cell centre.",
        verbose_name="Hlídání piva: šířka",
    )
    beer_watch_lng = models.FloatField(
        null=True, blank=True, help_text="Longitude of the beer-watch grid cell centre.",
        verbose_name="Hlídání piva: délka",
    )
    beer_watch_located_at = models.DateTimeField(
        null=True, blank=True, help_text="When the app last sent the beer-watch cell.",
        verbose_name="Hlídání piva: poloha zjištěna",
    )
    beer_watch_radius_m = models.PositiveIntegerField(
        default=3000, help_text="How far from the cell a watched beer on tap is reported.",
        verbose_name="Hlídání piva: okruh (m)",
    )

    # ---------- subscription / restore-purchases scaffold ----------
    subscription_tier = models.CharField(
        max_length=16,
        choices=SubscriptionTier.choices,
        default=SubscriptionTier.FREE,
        db_index=True,
        help_text="Current entitlement tier. Free until a receipt is verified.",
        verbose_name="Předplatné",
    )
    subscription_status = models.CharField(
        max_length=32,
        choices=SubscriptionStatus.choices,
        default=SubscriptionStatus.INACTIVE,
        db_index=True,
        help_text="Current subscription state; pending_verification means restore data was received.",
        verbose_name="Stav předplatného",
    )
    subscription_platform = models.CharField(
        max_length=16,
        blank=True,
        default="",
        help_text="Store platform for the latest known purchase, e.g. apple or google.",
        verbose_name="Obchod s předplatným",
    )
    subscription_product_id = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="Store product id for the latest known purchase.",
        verbose_name="Produkt předplatného (technické)",
    )
    subscription_original_transaction_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        db_index=True,
        help_text="Stable store purchase id used for future restore-purchases verification.",
        verbose_name="ID nákupu (technické)",
    )
    subscription_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Expiry reported by a verified subscription provider, when available.",
        verbose_name="Předplatné vyprší",
    )
    subscription_updated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When subscription metadata last changed.",
        verbose_name="Předplatné změněno",
    )

    # ---------- profile (populated once the account is claimed) ----------
    nickname = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        db_index=True,
        help_text="Unique public handle (3–20 chars [a-zA-Z0-9_.]), user-picked. "
        "Casing is preserved; uniqueness is case-insensitive via the "
        "uniq_account_nickname_ci functional constraint. NULL for accounts that "
        "have not set one yet.",
        verbose_name="Přezdívka",
    )
    display_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Optional real name (free text).",
        verbose_name="Jméno",
    )
    avatar = models.ImageField(
        upload_to=account_avatar_path,
        max_length=255,
        blank=True,
        default="",
        help_text="Uploaded profile picture, stored on local disk as a 256px "
        "square webp. Empty when the account has no avatar (client renders an "
        "initials fallback).",
        verbose_name="Profilovka",
    )
    is_public = models.BooleanField(
        default=True,
        db_index=True,
        help_text="Public profile (opt-out). Gates global search and "
        "leaderboards; friends always see the profile regardless.",
        verbose_name="Veřejný profil",
    )
    excluded_from_leaderboards = models.BooleanField(
        default=False,
        help_text="Manually exclude this account from global leaderboard scores and listings.",
        verbose_name="Vyřazen ze žebříčků",
    )
    show_as_pub_regular = models.BooleanField(
        default=False,
        help_text="Opt-in: list my nickname and beer count among the regulars on the pages "
        "of pubs where I drank the most. Needs a public profile.",
        verbose_name="Ukazovat mezi štamgasty",
    )

    # ---------- lifecycle / deletion ----------
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
        help_text="ACTIVE, or PENDING_DELETION during the soft-delete grace window.",
        verbose_name="Stav",
    )
    deleted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When deletion was requested. Hard purge happens after the grace window.",
        verbose_name="Smazání požádáno",
    )

    # ---------- timestamps ----------
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    last_seen_at = models.DateTimeField(auto_now=True, verbose_name="Naposledy v appce")

    class Meta:
        verbose_name = "účet"
        verbose_name_plural = "účty"
        ordering = ["-created_at"]
        constraints = [
            # Case-insensitive unique handle as a functional PARTIAL index on
            # Lower(nickname). The partial condition skips NULL/'' rows so every
            # account without a handle coexists. This works identically on
            # sqlite and Postgres (Django >= 4.0) and — crucially — adds a plain
            # functional unique index, NOT the varchar_pattern_ops "_like" index
            # that a column-level unique=True / db_index pairing produces (the
            # footgun that broke migration 0004). Uniqueness comes ONLY from this
            # constraint; the column itself is a plain btree (db_index=True).
            models.UniqueConstraint(
                Lower("nickname"),
                name="uniq_account_nickname_ci",
                condition=~Q(nickname="") & Q(nickname__isnull=False),
            ),
        ]

    def __str__(self) -> str:
        if self.nickname:
            return f"@{self.nickname}"
        return self.display_name or f"Bez přezdívky, od {czech_day(self.created_at)}"

    # --- DRF auth duck-typing -------------------------------------------------
    # AccountTokenAuthentication returns an Account as request.user, so DRF's
    # IsAuthenticated permission checks `request.user.is_authenticated`. Account
    # is not a Django user, so expose the two attributes DRF relies on.
    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    # --- account-claim helpers ------------------------------------------------
    # "Anonymous" (above) is the DRF duck-typing flag and is always False so the
    # IsAuthenticated permission passes for any token holder. Whether the account
    # has been CLAIMED with a real credential is a separate question answered here.
    @property
    def has_email_credential(self) -> bool:
        return EmailCredential.objects.filter(account=self).exists()

    @property
    def is_claimed(self) -> bool:
        """True once a real credential (email/password or a social identity) is
        attached. A fresh device account is unclaimed (anonymous)."""
        return self.has_email_credential or self.identities.exists()

    @property
    def primary_email(self) -> str:
        """Best contact email: the password email if set, else a social one."""
        cred = EmailCredential.objects.filter(account=self).first()
        if cred:
            return cred.email
        identity = self.identities.exclude(email="").first()
        return identity.email if identity else ""

    @property
    def email_is_verified(self) -> bool:
        """Whether the account's email/password credential is verified."""
        cred = EmailCredential.objects.filter(account=self).first()
        return bool(cred and cred.email_verified)

    def auth_methods(self) -> list[str]:
        """The provider keys the account can sign in with ('email', 'google',
        'apple') — used to enforce the never-remove-your-last-credential rule."""
        methods = ["email"] if self.has_email_credential else []
        methods += list(self.identities.values_list("provider", flat=True))
        return methods


class AccountIdentityAlias(models.Model):
    """A retired public UUID that still resolves to its merged account.

    Shared game queues can outlive an anonymous-to-claimed account merge on a
    different phone. The alias lets those already-durable events name the same
    player without preserving the deleted account or exposing a lookup API.
    """

    public_id = models.UUIDField(unique=True)
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="identity_aliases",
    )
    created_at = models.DateTimeField(auto_now_add=True)


class AccountDeletionOperation(models.Model):
    """Opaque durable proof that one account-deletion request completed.

    The client generates ``operation_id`` with UUIDv4 entropy before sending
    DELETE /v1/account/me.  A row is inserted in the same database transaction
    that schedules the deletion, so a client that loses the 204 response (or
    cannot persist it locally) can later query the public status endpoint using
    the unguessable operation id.

    Deliberately store no account foreign key or account snapshot.  A one-way,
    domain-separated fingerprint binds replays to the original account without
    retaining account data or disappearing during the later hard purge.
    """

    operation_id = models.UUIDField(primary_key=True, editable=False)
    account_fingerprint = models.CharField(max_length=64, editable=False, db_index=True)
    completed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Account deletion operation"
        verbose_name_plural = "Account deletion operations"
        ordering = ["-completed_at"]
        indexes = [
            models.Index(fields=["completed_at"], name="accdelop_completed_idx"),
        ]

    def __str__(self) -> str:
        # operation_id is a bearer-like recovery capability; never surface it in
        # admin labels, logs, or exception strings through the model repr.
        return "AccountDeletionOperation(completed)"


class AccountMergeOperation(models.Model):
    """Durably bind one anonymous credential transition to one target.

    The UUID is generated and persisted by the client before it starts auth.
    Both account identifiers are stored only as domain-separated fingerprints,
    so the binding survives deletion of the anonymous source without retaining
    an account foreign key or exposing an identifier in diagnostics.
    """

    operation_id = models.UUIDField(primary_key=True, editable=False)
    source_account_fingerprint = models.CharField(max_length=64, editable=False)
    target_account_fingerprint = models.CharField(max_length=64, editable=False)
    completed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Account merge operation"
        verbose_name_plural = "Account merge operations"
        ordering = ["-completed_at"]
        indexes = [
            models.Index(fields=["completed_at"], name="accmergeop_completed_idx"),
        ]

    def __str__(self) -> str:
        # operation_id is a bearer-like idempotency capability.
        return "AccountMergeOperation(completed)"


class AuthToken(models.Model):
    """A bearer token (session) for an Account.

    Supersedes the single ``Account.token_hash`` field: an account can hold many
    tokens (one per device / sign-in), each independently revocable. Only the
    SHA-256 digest of the raw token is stored (same scheme as the legacy field),
    so a DB leak exposes no usable credential. Revocation = delete the row;
    "log out everywhere" = delete all rows for the account; account deletion
    cascades these away.
    """

    class Kind(models.TextChoices):
        DEVICE = "device", "Device"  # anonymous device bootstrap (POST /v1/account)
        SESSION = "session", "Session"  # issued after a credential / social login

    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="auth_tokens",
    )
    token_hash = models.CharField(
        max_length=64,
        unique=True,
        # No db_index — unique=True already creates the exact-match lookup index;
        # adding it would create a redundant Postgres varchar_pattern_ops "_like"
        # index (the footgun that broke migration 0004 on Account.token_hash).
        help_text="SHA-256 hex digest of the raw bearer token.",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.SESSION)
    device_label = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Optional human label, e.g. 'iPhone 16 / app 1.2'.",
    )
    deletion_epoch = models.BigIntegerField(
        default=0,
        help_text=(
            "Snapshot of Account.deletion_epoch at issuance; never exposed "
            "on the wire or in request logs."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Optional absolute expiry. NULL = never expires (revoke by row).",
    )

    class Meta:
        verbose_name = "Auth token"
        verbose_name_plural = "Auth tokens"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"AuthToken({self.kind} for account {self.account_id})"

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= timezone.now()


class PushDevice(models.Model):
    """One Expo push-token registration for an account-owned device.

    Stores no location or pub context. The mobile app decides locally when a pub
    reminder is appropriate; this row serves
    account/device-targeted pushes and lets users disable a token cleanly.
    """

    class Platform(models.TextChoices):
        IOS = "ios", "iOS"
        ANDROID = "android", "Android"
        UNKNOWN = "unknown", "Neznámá"

    class PermissionStatus(models.TextChoices):
        GRANTED = "granted", "Povoleno"
        DENIED = "denied", "Zakázáno"
        UNDETERMINED = "undetermined", "Nerozhodnuto"

    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="push_devices",
        verbose_name="Účet",
    )
    push_token = models.CharField(
        max_length=512,
        unique=True,
        help_text="Expo push token. Needed to send notifications; never log it.",
        verbose_name="Push token (technické)",
    )
    platform = models.CharField(
        max_length=16,
        choices=Platform.choices,
        default=Platform.UNKNOWN,
        db_index=True,
        verbose_name="Platforma",
    )
    permission_status = models.CharField(
        max_length=16,
        choices=PermissionStatus.choices,
        default=PermissionStatus.UNDETERMINED,
        db_index=True,
        verbose_name="Povolení notifikací",
    )
    enabled = models.BooleanField(default=True, db_index=True, verbose_name="Zapnuto")
    # Parta pushes only; beer-watch pushes ignore it. Released apps never send it.
    friend_push_enabled = models.BooleanField(default=True, verbose_name="Notifikace od kamarádů")
    # Optional ordering marker from newer installs. Old released clients omit it.
    client_revision = models.PositiveBigIntegerField(null=True, blank=True, verbose_name="Revize z appky (technické)")
    app_version = models.CharField(max_length=64, blank=True, default="", verbose_name="Verze appky")
    locale = models.CharField(
        max_length=8,
        blank=True,
        default="",
        help_text=(
            "App language of this device ('cs' or 'en'). Empty means unknown, "
            "which renders Czech. Released app versions never send it.",
        ),
        verbose_name="Jazyk",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")
    last_registered_at = models.DateTimeField(auto_now=True, db_index=True, verbose_name="Naposledy registrováno")

    class Meta:
        verbose_name = "push zařízení"
        verbose_name_plural = "push zařízení"
        ordering = ["-last_registered_at"]
        indexes = [
            models.Index(fields=["account", "enabled"]),
            models.Index(fields=["platform", "enabled"]),
        ]

    def __str__(self) -> str:
        return f"{self.get_platform_display()}, {account_label(self)}"


class Friendship(models.Model):
    """A friend request or accepted friendship between two accounts.

    The directed requester/recipient pair preserves who asked whom while the
    view layer treats ACCEPTED rows as an undirected friendship. A reverse
    pending request is accepted instead of creating a duplicate row.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    requester = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="sent_friendships",
    )
    recipient = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="received_friendships",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Friendship"
        verbose_name_plural = "Friendships"
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["requester", "recipient"],
                name="unique_directed_friendship",
            ),
            models.CheckConstraint(
                condition=~Q(requester=models.F("recipient")),
                name="friendship_no_self_request",
            ),
        ]
        indexes = [
            models.Index(fields=["requester", "status"]),
            models.Index(fields=["recipient", "status"]),
        ]

    def __str__(self) -> str:
        return f"Friendship({self.requester_id}->{self.recipient_id} {self.status})"


class Follow(models.Model):
    """A one-way subscription to another account's public beer activity."""

    follower = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="following_set",
    )
    target = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="follower_set",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Follow"
        verbose_name_plural = "Follows"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["follower", "target"],
                name="unique_follow_pair",
            ),
            models.CheckConstraint(
                condition=~Q(follower=models.F("target")),
                name="follow_no_self",
            ),
        ]
        indexes = [
            models.Index(
                fields=["follower", "-created_at"],
                name="pubs_follow_follower_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Follow({self.follower_id} -> {self.target_id})"


class FriendPubActivity(models.Model):
    """An explicit, short-lived "I'm at this pub" activity shared to friends.

    This is not a GPS trail. The row is created only from a user-confirmed pub
    session, stores the pub identity needed for friends to join, and expires so
    old evenings stop being visible.

    Since Parta 3.0 a row carries a ``kind``: a ``live`` row is the classic
    "I'm here now" broadcast, a ``plan`` row is a future "Dnes v 20:00" intent
    that a worker cron converts to ``live`` at ``scheduled_for``. The
    single-active-row invariant the view enforces is per-kind, so one live
    broadcast and one plan may coexist for the same account. The row is also the
    host for reactions (see ``FriendActivityReaction``).
    """

    class Kind(models.TextChoices):
        LIVE = "live", "Live"  # classic "I'm at this pub now" broadcast
        PLAN = "plan", "Plan"  # future intent, converted to live at scheduled_for

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="friend_pub_activities",
    )
    client_id = models.UUIDField(
        help_text="Client-generated idempotency key for the shared pub session."
    )
    cache_key = models.CharField(max_length=12, db_index=True)
    name = models.TextField(help_text="Pub name as the client saw it.")
    lat = models.FloatField()
    lng = models.FloatField()
    city = models.TextField(blank=True, default="")
    external_id = models.TextField(blank=True, default="")
    message = models.CharField(max_length=160, blank=True, default="")
    kind = models.CharField(
        max_length=8,
        choices=Kind.choices,
        default=Kind.LIVE,
        db_index=True,
        help_text="live = broadcasting now; plan = a future intent to convert to live.",
    )
    scheduled_for = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Target time for a plan (the 'Dnes v 20:00'); NULL for live rows.",
    )
    reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the afternoon plan reminder was pushed, so it fires once.",
    )
    # Plans v2 (new look). Empty place_kind marks a row from a released client:
    # one plan at a time, always a pub. Newer clients send pub/home/custom.
    place_kind = models.CharField(
        max_length=8,
        blank=True,
        default="",
        help_text="'' legacy pub row; pub / home / custom from the new look.",
    )
    address = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Free-text address of a home or custom place. Only invitees ever read it.",
    )
    last_reminded_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the host last nudged the silent invitees, for the cooldown.",
    )
    guest_token_hash = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        help_text="SHA-256 of the guest link token; set when the host first reads the link.",
    )
    started_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Friend pub activity"
        verbose_name_plural = "Friend pub activities"
        ordering = ["-started_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_friend_activity_per_account_client_id",
            )
        ]
        indexes = [
            models.Index(fields=["account", "active", "expires_at"]),
            models.Index(fields=["cache_key", "active", "expires_at"]),
            # Cron scan for plans to remind / convert.
            models.Index(fields=["kind", "active", "scheduled_for"]),
            # my_plan / friends' plans dashboard slice.
            models.Index(fields=["account", "kind", "active", "scheduled_for"]),
        ]

    def __str__(self) -> str:
        return f"FriendPubActivity({self.account_id} @ {self.name} until {self.expires_at:%Y-%m-%d %H:%M})"


class FriendPubActivityRecipient(models.Model):
    """Optional visibility target for a friend pub activity.

    No rows for an activity means the legacy behavior: visible to every accepted
    friend. Rows present means only those accounts can see/respond to the
    activity, after the usual friendship/block gates.
    """

    activity = models.ForeignKey(
        "pubs.FriendPubActivity",
        on_delete=models.CASCADE,
        related_name="target_recipients",
    )
    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="targeted_friend_pub_activities",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Friend pub activity recipient"
        verbose_name_plural = "Friend pub activity recipients"
        constraints = [
            models.UniqueConstraint(
                fields=["activity", "account"],
                name="unique_friend_activity_recipient",
            )
        ]
        indexes = [
            models.Index(fields=["activity", "account"]),
            models.Index(fields=["account", "activity"]),
        ]

    def __str__(self) -> str:
        return f"FriendPubActivityRecipient({self.activity_id} -> {self.account_id})"


class FriendNotification(models.Model):
    """In-app social notification, optionally mirrored as an Expo push."""

    class Kind(models.TextChoices):
        FRIEND_REQUEST = "friend_request", "Friend request"
        FRIEND_ACCEPTED = "friend_accepted", "Friend accepted"
        FRIEND_AT_PUB = "friend_at_pub", "Friend at pub"
        # A friend RSVP'd "Jdu" to my active broadcast (the svolávací smyčka).
        FRIEND_RSVP = "friend_rsvp", "Friend RSVP"
        # Someone cheered ("na zdraví") my activity.
        FRIEND_CHEERS = "friend_cheers", "Friend cheers"
        # A friend planned a pub tonight (RSVP-forward plan).
        FRIEND_PLAN = "friend_plan", "Friend plan"
        # A friend invited me to their tour de pub.
        FRIEND_TOUR_INVITE = "friend_tour_invite", "Friend tour invite"
        # A friend nudged me directly, without a pub ("cinknutí").
        FRIEND_PING = "friend_ping", "Friend ping"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    recipient = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="friend_notifications",
    )
    actor = models.ForeignKey(
        "pubs.Account",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="friend_notifications_sent",
    )
    friendship = models.ForeignKey(
        "pubs.Friendship",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notifications",
    )
    activity = models.ForeignKey(
        "pubs.FriendPubActivity",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notifications",
    )
    kind = models.CharField(max_length=32, choices=Kind.choices, db_index=True)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=240)
    pub_cache_key = models.CharField(max_length=12, blank=True, default="")
    pub_name = models.CharField(max_length=200, blank=True, default="")
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Friend notification"
        verbose_name_plural = "Friend notifications"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "read_at", "created_at"]),
            models.Index(fields=["recipient", "kind", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"FriendNotification({self.kind} -> {self.recipient_id})"


class FriendActivityResponse(models.Model):
    """One friend's RSVP to a FriendPubActivity (the "svolávací smyčka" loop).

    A responder picks Going / Maybe / Can't against an owner's active broadcast.
    Identity is (activity, account) so a re-tap upserts the same row. Both FKs
    CASCADE, so the row wipes naturally when either the activity expires-and is
    pruned or the responder's account is deleted/merged-away — no per-account
    merge handling is required (mirrors how FriendPubActivity itself is not moved
    on account merge; an anonymous merge source holds no friend graph anyway).
    Self-response on one's own activity is rejected in the view, not the DB.
    """

    class Response(models.TextChoices):
        GOING = "going", "Going"
        MAYBE = "maybe", "Maybe"
        CANT = "cant", "Can't"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    activity = models.ForeignKey(
        "pubs.FriendPubActivity",
        on_delete=models.CASCADE,
        related_name="responses",
    )
    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="activity_responses",
    )
    response = models.CharField(
        max_length=8,
        choices=Response.choices,
        default=Response.GOING,
        # No db_index: counts are tallied in Python over prefetched rows, and the
        # composite Index(fields=["activity", "response"]) in Meta covers any
        # future filtered query. A standalone btree + varchar_pattern_ops index on
        # a 3-value enum on this write-path table would only add write cost.
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Friend activity response"
        verbose_name_plural = "Friend activity responses"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["activity", "account"],
                name="unique_activity_response_per_account",
            )
        ]
        indexes = [
            models.Index(fields=["activity", "response"]),
        ]

    def __str__(self) -> str:
        return f"FriendActivityResponse({self.account_id} -> {self.activity_id}: {self.response})"


class FriendActivityMessage(models.Model):
    """One message in the Domluva of a ping or plan.

    Everyone who can see the activity reads it. ``client_id`` makes a retried
    send idempotent, and soft removal keeps a retry from bringing a deleted
    message back. Rows go with the activity (CASCADE), which the prune job
    deletes a few days after it ends.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    client_id = models.UUIDField(help_text="Client-generated idempotency key.")
    activity = models.ForeignKey(
        "pubs.FriendPubActivity",
        on_delete=models.CASCADE,
        related_name="messages",
    )
    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="activity_messages",
    )
    body = models.CharField(max_length=300)
    is_removed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Friend activity message"
        verbose_name_plural = "Friend activity messages"
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_activity_message_account_client",
            )
        ]
        indexes = [
            models.Index(fields=["activity", "is_removed", "created_at"], name="activity_message_visible_idx"),
        ]

    def __str__(self) -> str:
        return f"FriendActivityMessage({self.account_id} -> {self.activity_id})"


class FriendActivityChatState(models.Model):
    """How far one person has read the Domluva, and whether they muted it."""

    activity = models.ForeignKey(
        "pubs.FriendPubActivity",
        on_delete=models.CASCADE,
        related_name="chat_states",
    )
    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="activity_chat_states",
    )
    read_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="created_at of the newest message this person has seen.",
    )
    muted = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Friend activity chat state"
        verbose_name_plural = "Friend activity chat states"
        constraints = [
            models.UniqueConstraint(
                fields=["activity", "account"],
                name="unique_activity_chat_state_per_account",
            )
        ]

    def __str__(self) -> str:
        return f"FriendActivityChatState({self.account_id} -> {self.activity_id})"


class FriendPlanGuest(models.Model):
    """An answer to a plan from someone without an account, through the guest link.

    The guest is only a name. ``device_hash`` is the SHA-256 of a random cookie,
    so one browser keeps one answer per plan and can change it. Rows go with
    the plan (CASCADE), which the prune job deletes a few days after it ends.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    activity = models.ForeignKey(
        "pubs.FriendPubActivity",
        on_delete=models.CASCADE,
        related_name="guests",
    )
    device_hash = models.CharField(max_length=64)
    name = models.CharField(max_length=30)
    response = models.CharField(
        max_length=8,
        choices=FriendActivityResponse.Response.choices,
        default=FriendActivityResponse.Response.GOING,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Friend plan guest"
        verbose_name_plural = "Friend plan guests"
        ordering = ["created_at", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["activity", "device_hash"],
                name="unique_plan_guest_per_device",
            )
        ]

    def __str__(self) -> str:
        return f"FriendPlanGuest({self.activity_id}: {self.response})"


class FriendActivityReaction(models.Model):
    """One friend's lightweight reaction to a FriendPubActivity (the "Na zdraví" loop).

    This is the quiet-majority counterpart to ``FriendActivityResponse``: a RSVP
    says "I'm coming", a reaction is a low-cost acknowledgement ("cheers"). Unlike
    a RSVP, a reaction is allowed against a past / expired activity (cheering the
    memory from the feed) — that gate lives in the view, not the DB. Identity is
    (activity, account) so a re-tap upserts the same row. Both FKs CASCADE, so the
    row wipes naturally when the activity is pruned or the account is deleted —
    same rationale as ``FriendActivityResponse``. The single ``kind`` today plus
    the ``(activity, kind)`` index leave room for more glyphs later without another
    migration.
    """

    class Kind(models.TextChoices):
        CHEERS = "cheers", "Cheers"  # pivní "na zdraví"; extensible later

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    activity = models.ForeignKey(
        "pubs.FriendPubActivity",
        on_delete=models.CASCADE,
        related_name="reactions",
    )
    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="activity_reactions",
    )
    kind = models.CharField(
        max_length=16,
        choices=Kind.choices,
        default=Kind.CHEERS,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Friend activity reaction"
        verbose_name_plural = "Friend activity reactions"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["activity", "account"],
                name="unique_reaction_per_account",
            )
        ]
        indexes = [
            models.Index(fields=["activity", "kind"]),
        ]

    def __str__(self) -> str:
        return f"FriendActivityReaction({self.account_id} -> {self.activity_id}: {self.kind})"


class FriendHomeCheckin(models.Model):
    """A guest who arrived at a friend's home evening ("Jsem u Kláry").

    The evening is the host's ``FriendPubActivity`` with ``place_kind=home``.
    Stores only that the guest is there, never where: the address lives on the
    activity and is read by invitees only. Leaving keeps the row with
    ``left_at`` so an offline retry of the arrival cannot silently undo it.
    """

    activity = models.ForeignKey(
        "pubs.FriendPubActivity",
        on_delete=models.CASCADE,
        related_name="home_checkins",
    )
    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="home_checkins",
    )
    client_id = models.UUIDField(help_text="Client idempotency key of the arrival.")
    joined_at = models.DateTimeField(default=timezone.now)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Friend home check-in"
        verbose_name_plural = "Friend home check-ins"
        ordering = ["joined_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["activity", "account"], name="unique_home_checkin_per_account"
            )
        ]
        indexes = [models.Index(fields=["account", "left_at"])]

    def __str__(self) -> str:
        return f"FriendHomeCheckin({self.account_id} @ {self.activity_id})"


class PartyEvening(models.Model):
    """One explicit shared pub evening, separate from private diary visits."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    client_id = models.UUIDField(
        help_text="Host-generated idempotency key for offline create retries."
    )
    join_code = models.CharField(max_length=8, unique=True, db_index=True)
    host = models.ForeignKey(
        "pubs.Account",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hosted_party_evenings",
    )
    pub_name = models.CharField(max_length=200)
    pub_city = models.CharField(max_length=120, blank=True, default="")
    active = models.BooleanField(default=True, db_index=True)
    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-started_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["host", "client_id"], name="unique_party_evening_host_client"
            )
        ]
        indexes = [
            models.Index(
                fields=["host", "active", "started_at"],
                name="pubs_partye_host_id_310b62_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{self.pub_name}, {czech_day(self.started_at)}"


class PartyEveningCode(models.Model):
    """A stable join-code reservation for a canonical or merged table.

    Account login can discover two offline copies of one logical evening and
    collapse them. Phones may already have durable end/leave actions or links
    carrying either code. Keeping every live and retired code in this one unique
    namespace prevents a concurrent new table from reusing a retired code.
    """

    join_code = models.CharField(max_length=8, unique=True)
    evening = models.ForeignKey(
        PartyEvening,
        on_delete=models.CASCADE,
        related_name="codes",
    )
    created_at = models.DateTimeField(auto_now_add=True)


class PartyEveningMember(models.Model):
    """Explicit opt-in membership; leaving keeps the audit row but revokes access."""

    evening = models.ForeignKey(PartyEvening, on_delete=models.CASCADE, related_name="memberships")
    account = models.ForeignKey(
        "pubs.Account", on_delete=models.CASCADE, related_name="party_evening_memberships"
    )
    active = models.BooleanField(default=True, db_index=True)
    joined_at = models.DateTimeField(default=timezone.now)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["evening", "account"], name="unique_party_evening_member"
            )
        ]
        indexes = [
            models.Index(
                fields=["account", "active", "joined_at"],
                name="pubs_partye_account_bf67fe_idx",
            )
        ]


class PartyEveningDrink(models.Model):
    """A drink shared explicitly into a party evening, not a private diary copy."""

    evening = models.ForeignKey(
        PartyEvening, on_delete=models.CASCADE, related_name="shared_drinks"
    )
    account = models.ForeignKey(
        "pubs.Account", on_delete=models.CASCADE, related_name="party_evening_drinks"
    )
    client_id = models.UUIDField()
    beer_name = models.CharField(max_length=120)
    quantity = models.PositiveSmallIntegerField(default=1)
    shared_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["shared_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"], name="unique_party_evening_drink_client"
            )
        ]
        indexes = [
            models.Index(
                fields=["evening", "shared_at"],
                name="pubs_partye_evening_c017e6_idx",
            )
        ]


class FriendInviteCode(models.Model):
    """A reusable, opaque invite code for the "add me to your parta" growth loop.

    The link / QR carries only this random ``code`` — never the account id,
    nickname or any stable identifier — so there is NO PII in the link; the
    inviter's identity is resolved server-side only after the scanner authenticates.
    The code is short (QR-friendly), revocable, expiry-bounded, and reusable at the
    table (one code, many scanners) until it expires. Enumeration is blunted by the
    ~72-bit entropy of ``secrets.token_urlsafe(9)`` plus endpoint throttling. One
    active code per account is reused until expiry; a fresh one is minted on demand.
    """

    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="invite_codes",
    )
    code = models.CharField(
        max_length=32,
        unique=True,
        # No db_index: unique=True already creates the exact-match lookup index
        # (all reads are `code=`). Adding db_index=True would create a redundant
        # Postgres varchar_pattern_ops "_like" index — the footgun that broke
        # migration 0004 (see AuthToken.token_hash).
        help_text="Opaque random invite code, ~72 bits (secrets.token_urlsafe(9)).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    revoked = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Friend invite code"
        verbose_name_plural = "Friend invite codes"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["account", "revoked", "expires_at"]),
        ]

    def __str__(self) -> str:
        return f"FriendInviteCode({self.account_id} until {self.expires_at:%Y-%m-%d %H:%M})"


class FriendBlock(models.Model):
    """One account blocking another (safety).

    Blocking is directed (blocker -> blocked) but enforced bidirectionally in the
    view layer: a block hides both parties from each other's search, requests,
    activities, reactions and pushes. Both FKs CASCADE so a block wipes when either
    account is deleted. Self-block is rejected at the DB via a check constraint.
    """

    blocker = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="blocks_made",
    )
    blocked = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="blocks_received",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Friend block"
        verbose_name_plural = "Friend blocks"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["blocker", "blocked"], name="unique_block_pair"),
            models.CheckConstraint(
                condition=~Q(blocker=models.F("blocked")),
                name="block_no_self",
            ),
        ]
        indexes = [
            models.Index(fields=["blocker"]),
            models.Index(fields=["blocked"]),
        ]

    def __str__(self) -> str:
        return f"FriendBlock({self.blocker_id} -> {self.blocked_id})"


BEER_CHECKIN_TAGS = (
    "crisp",
    "great_foam",
    "smooth",
    "watery",
    "stale",
    "overpriced",
    "one_more",
    "never_again",
)
BEER_CHECKIN_MAX_TAGS = 3


class BeerCheckIn(models.Model):
    """One beer diary check-in, optionally visible to accepted friends.

    A check-in is explicitly user-entered. It stores the selected pub identity
    only when the user supplies one and never stores raw GPS. Identity is
    (account, client_id) so offline retries upsert the same row instead of
    duplicating the user's evening.
    """

    class Visibility(models.TextChoices):
        PRIVATE = "private", "Private"
        FRIENDS = "friends", "Friends"
        # Opt-in: friends still see it, and it shows as a review on the beer page.
        PUBLIC = "public", "Public"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="beer_checkins",
    )
    client_id = models.UUIDField(help_text="Client-generated idempotency key.")
    beer_name = models.TextField(help_text="Beer name (1..120 chars, enforced by serializer).")
    brewery_name = models.TextField(blank=True, default="")
    beer_product = models.ForeignKey(
        "pubs.BeerProduct",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="checkins",
        help_text="Matched canonical beer product used by diary statistics.",
    )
    beer_style = models.TextField(blank=True, default="")
    abv = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    quantity = models.PositiveSmallIntegerField(default=1)
    price_czk = models.PositiveIntegerField(null=True, blank=True)
    rating = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    tags = models.JSONField(default=list, blank=True)
    note = models.TextField(blank=True, default="")
    pub_cache_key = models.CharField(max_length=12, blank=True, default="", db_index=True)
    pub_name = models.TextField(blank=True, default="")
    pub_city = models.TextField(blank=True, default="")
    visit_client_id = models.UUIDField(null=True, blank=True, db_index=True)
    visibility = models.CharField(
        max_length=16,
        choices=Visibility.choices,
        default=Visibility.PRIVATE,
        db_index=True,
    )
    beer_key = models.CharField(max_length=100, db_index=True)
    brewery_key = models.CharField(max_length=80, blank=True, default="", db_index=True)
    checked_in_at = models.DateTimeField(default=timezone.now, db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Beer check-in"
        verbose_name_plural = "Beer check-ins"
        ordering = ["-checked_in_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_beer_checkin_per_account_client_id",
            )
        ]
        indexes = [
            models.Index(fields=["account", "checked_in_at"]),
            models.Index(
                fields=["account", "beer_key", "brewery_key", "checked_in_at"],
                name="pubs_beer_memory_idx",
            ),
            models.Index(fields=["visibility", "checked_in_at"]),
            models.Index(fields=["beer_key", "brewery_key", "checked_in_at"]),
        ]

    def __str__(self) -> str:
        return f"BeerCheckIn({self.account_id}: {self.beer_name})"


class BeerCheckInReaction(models.Model):
    """One lightweight reaction to a beer check-in."""

    class Kind(models.TextChoices):
        CHEERS = "cheers", "Cheers"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    checkin = models.ForeignKey(
        "pubs.BeerCheckIn",
        on_delete=models.CASCADE,
        related_name="reactions",
    )
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="beer_checkin_reactions",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.CHEERS)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Beer check-in reaction"
        verbose_name_plural = "Beer check-in reactions"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["checkin", "account"],
                name="unique_beer_checkin_reaction_per_account",
            )
        ]
        indexes = [
            models.Index(fields=["checkin", "kind"]),
        ]

    def __str__(self) -> str:
        return f"BeerCheckInReaction({self.account_id} -> {self.checkin_id}: {self.kind})"


class PublishedNight(models.Model):
    """One explicitly published, finished night in the public/friends feed.

    The mobile client owns ``client_id`` and ``updated_at``. The drinking day is
    the product identity, while the client id keeps released clients' offline
    retries and deletes idempotent. The API never stores a GPS trail, prices, or
    other implicit location history here.
    """

    class Visibility(models.TextChoices):
        FRIENDS = "friends", "Kamarádi"
        PUBLIC = "public", "Všichni"

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="published_nights",
        verbose_name="Účet",
    )
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True, verbose_name="Veřejné ID (technické)")
    client_id = models.CharField(
        max_length=128,
        help_text="Client-generated idempotency key.",
        verbose_name="ID z appky (technické)",
    )
    client_aliases = models.JSONField(
        default=list,
        blank=True,
        help_text="All released client ids that have addressed this drinking day.",
        verbose_name="Další ID z appky (technické)",
    )
    drinking_day = models.DateField(verbose_name="Den")
    started_at = models.DateTimeField(verbose_name="Začátek")
    ended_at = models.DateTimeField(verbose_name="Konec")
    beer_count = models.PositiveSmallIntegerField(verbose_name="Piva")
    wine_count = models.PositiveSmallIntegerField(verbose_name="Víno")
    soft_drink_count = models.PositiveSmallIntegerField(verbose_name="Nealko")
    shot_count = models.PositiveSmallIntegerField(verbose_name="Panáky")
    pub_names = models.JSONField(default=list, blank=True, verbose_name="Hospody")
    city = models.CharField(max_length=120, blank=True, default="", verbose_name="Město")
    duration_minutes = models.PositiveIntegerField(null=True, blank=True, verbose_name="Délka (min)")
    # Optional, author-written presentation. Released clients omit these
    # fields; the upsert view therefore preserves their current values unless
    # a newer client explicitly sends them.
    title = models.CharField(max_length=120, blank=True, default="", verbose_name="Název")
    roast_line = models.CharField(max_length=280, blank=True, default="", verbose_name="Hláška")
    roast_basis = models.CharField(max_length=280, blank=True, default="", verbose_name="Podklad hlášky (technické)")
    # Consent-filtered references only. They are resolved again for every
    # viewer, so a later block/privacy change immediately removes the snapshot
    # without rewriting the post. No party code, GPS, beer name, price or game
    # payload is copied into the published row.
    participant_ids = models.JSONField(default=list, blank=True, verbose_name="Účastníci (technické)")
    # Empty ``photo_ids`` shows the author's shared photos from that night;
    # ``hide_photos`` records that the author published it without any.
    photo_ids = models.JSONField(default=list, blank=True, verbose_name="Fotky (technické)")
    hide_photos = models.BooleanField(default=False, verbose_name="Skrýt fotky")
    game_ids = models.JSONField(default=list, blank=True, verbose_name="Hry (technické)")
    visibility = models.CharField(max_length=16, choices=Visibility.choices, db_index=True, verbose_name="Viditelnost")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(
        help_text="Client timestamp used as the last-write-wins conflict key.",
        verbose_name="Upraveno",
    )
    is_removed = models.BooleanField(default=False, verbose_name="Skryto")

    class Meta:
        verbose_name = "večer"
        verbose_name_plural = "večery"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_published_night_per_account_client_id",
            ),
            models.UniqueConstraint(
                fields=["account", "drinking_day"],
                name="unique_published_night_per_account_drinking_day",
            ),
        ]
        indexes = [
            models.Index(
                fields=["visibility", "-created_at"],
                name="pubs_night_vis_created_idx",
            ),
            models.Index(fields=["account", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"{account_label(self)}, {czech_day(self.drinking_day)}"


class PublishedNightPubReference(models.Model):
    """Indexed normalized pub identity for a published night's explicit names.

    Published nights intentionally do not persist GPS or an inferred venue id.
    This small child table makes the PubDetail activity feed correctly pageable
    without scanning private night payloads in application memory.
    """

    night = models.ForeignKey(
        PublishedNight,
        on_delete=models.CASCADE,
        related_name="pub_references",
    )
    # Unicode casefolding may expand an API-valid 80-character display name
    # (for example, German sharp-s becomes two characters). Keep the normalized
    # key wide enough for that expansion; the original display name limit stays
    # unchanged on PublishedNightRequestSerializer.
    name_key = models.CharField(max_length=255, db_index=True)

    class Meta:
        verbose_name = "Published night pub reference"
        verbose_name_plural = "Published night pub references"
        constraints = [
            models.UniqueConstraint(
                fields=["night", "name_key"],
                name="unique_published_night_pub_name",
            )
        ]


class NightRound(models.Model):
    """One account's symbolic round reaction on a published night."""

    night = models.ForeignKey(
        "pubs.PublishedNight",
        on_delete=models.CASCADE,
        related_name="rounds",
    )
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="night_rounds",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Night round"
        verbose_name_plural = "Night rounds"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["night", "account"],
                name="unique_night_round_per_account",
            )
        ]

    def __str__(self) -> str:
        return f"NightRound({self.account_id} -> {self.night_id})"


class PublishedNightComment(models.Model):
    """One explicit comment on a visible published night.

    ``client_id`` makes a retried mobile submit idempotent. Soft removal keeps
    moderation/audit relationships stable while every public read filters the
    body out. Comments never inherit access independently: the night visibility
    and bidirectional block rules are checked for every read and write.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True, verbose_name="Veřejné ID (technické)")
    client_id = models.UUIDField(help_text="Client-generated idempotency key.", verbose_name="ID z appky (technické)")
    night = models.ForeignKey(
        PublishedNight,
        on_delete=models.CASCADE,
        related_name="comments",
        verbose_name="Večer",
    )
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="published_night_comments",
        verbose_name="Účet",
    )
    body = models.CharField(max_length=500, verbose_name="Text")
    is_removed = models.BooleanField(default=False, db_index=True, verbose_name="Skryto")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "komentář"
        verbose_name_plural = "komentáře"
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_night_comment_account_client",
            )
        ]
        indexes = [
            models.Index(
                fields=["night", "is_removed", "created_at"],
                name="night_comment_visible_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{account_label(self)}: {clip(self.body)}"


def beer_photo_path(instance, filename: str) -> str:
    """Storage path for one beer diary photo.

    Keyed on the account's ``public_id`` and the photo's own ``public_id`` (both
    stable, never the PK), always ``.webp`` because the photo pipeline re-encodes
    every upload. Unlike the avatar path this one is IMMUTABLE — the file is
    written once and never overwritten, so no cache-bust query param is needed on
    the URL. ``filename`` is ignored on purpose — we never trust the
    client-supplied name or extension.
    """
    return f"beer-photos/{instance.account.public_id}/{instance.public_id}.webp"


def beer_photo_thumbnail_name(image_name: str) -> str:
    """Storage name of a photo's list thumbnail, derived from the photo's own name.

    File cleanup removes this name next to every queued photo, so a thumbnail
    written by any path can never outlive its photo.
    """
    root, _ext = os.path.splitext(image_name)
    return f"{root}.thumb.webp"


def feedback_attachment_path(instance, filename: str) -> str:
    """Stable path for one support screenshot/photo.

    The client filename is ignored. Accepted uploads are decoded and re-encoded
    as WebP before this path is used, stripping EXIF (including GPS).
    """
    account_key = instance.account.public_id if instance.account_id else "anonymous"
    return f"feedback-attachments/{account_key}/{instance.client_id}.webp"


class BeerPhoto(models.Model):
    """One beer diary photo, optionally tagged with a pub.

    Explicitly user-uploaded; stores the selected pub identity only when the
    user supplies one and never raw GPS. Identity is (account, client_id) so
    offline retries upsert the same row instead of duplicating the photo —
    mirrors :class:`BeerCheckIn`.
    """

    class Visibility(models.TextChoices):
        PRIVATE = "private", "Private"
        FRIENDS = "friends", "Friends"
        # Explicit opt-in from the new look; released clients never send it.
        PUBLIC = "public", "Public"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="beer_photos",
    )
    party_evening = models.ForeignKey(
        PartyEvening,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="party_photos",
        help_text="The shared evening this photo was taken during, if any.",
    )
    client_id = models.UUIDField(help_text="Client-generated idempotency key.")
    image = models.ImageField(upload_to=beer_photo_path)
    thumbnail = models.ImageField(max_length=255, blank=True, editable=False, db_default="")
    caption = models.CharField(max_length=280, blank=True, default="")
    pub_cache_key = models.CharField(max_length=12, blank=True, default="", db_index=True)
    pub_name = models.TextField(blank=True, default="")
    pub_city = models.TextField(blank=True, default="")
    # Optional beer tag. ``beer_key`` uses the BeerCheckIn identity: the
    # catalogue product key when the name matches, otherwise the text hash.
    beer_name = models.CharField(max_length=200, blank=True, default="")
    beer_key = models.CharField(max_length=100, blank=True, default="", db_index=True)
    visibility = models.CharField(
        max_length=16,
        choices=Visibility.choices,
        default=Visibility.FRIENDS,
        db_index=True,
    )
    taken_at = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        help_text="Client-provided capture time; defaults to upload time.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Beer photo"
        verbose_name_plural = "Beer photos"
        ordering = ["-taken_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_beer_photo_per_account_client_id",
            )
        ]
        indexes = [
            models.Index(fields=["account", "-taken_at"]),
            models.Index(
                fields=["party_evening", "taken_at"],
                name="pubs_photo_party_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"BeerPhoto({self.account_id}: {self.public_id})"


class BeerPhotoDeletionTombstone(models.Model):
    """Durable cancellation for one client-generated beer-photo identity.

    Native multipart uploads may finish on the server after the phone has
    aborted its request. Keeping the deleted ``client_id`` server-side makes a
    concurrent or replayed upload a no-op instead of resurrecting a photo the
    user explicitly removed. The marker contains no image, caption, pub, or
    location data and is bounded by the account's photo-upload identities.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="beer_photo_deletion_tombstones",
    )
    client_id = models.UUIDField(help_text="Deleted client-generated idempotency key.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Beer photo deletion tombstone"
        verbose_name_plural = "Beer photo deletion tombstones"
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_beer_photo_deletion_per_account_client",
            )
        ]

    def __str__(self) -> str:
        return f"BeerPhotoDeletionTombstone({self.account_id}: {self.client_id})"


class BeerPhotoFileDeletion(models.Model):
    """Durable outbox entry for removing account-owned media from storage.

    The historical model name predates avatar cleanup. The database row is
    intentionally separate from the owning account/photo: public queries can
    stop exposing deleted media immediately while a transient storage error
    remains retryable. ``account`` uses ``SET_NULL`` so an account purge cannot
    erase the only remaining pointer to a file that still needs to be removed
    from the public media volume.
    """

    class FileKind(models.TextChoices):
        BEER_PHOTO = "beer_photo", "Beer photo"
        AVATAR = "avatar", "Avatar"
        FEEDBACK_ATTACHMENT = "feedback", "Feedback attachment"

    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pending_beer_photo_file_deletions",
    )
    client_id = models.UUIDField(
        null=True,
        blank=True,
        help_text=(
            "Client identity of the deleted beer photo; null for avatars "
            "and feedback attachments."
        ),
    )
    photo_public_id = models.UUIDField(
        null=True,
        blank=True,
        help_text="Former public id, retained only while file cleanup is pending.",
    )
    image_name = models.CharField(
        max_length=500,
        unique=True,
        help_text="Storage-relative file name queued for deletion.",
    )
    file_kind = models.CharField(
        max_length=16,
        choices=FileKind.choices,
        default=FileKind.BEER_PHOTO,
        help_text="Selects the Django storage field used for physical cleanup.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_attempted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Beer photo file deletion"
        verbose_name_plural = "Beer photo file deletions"
        indexes = [
            models.Index(
                fields=["account", "client_id"],
                name="photo_file_del_client_idx",
            ),
            models.Index(
                fields=["account", "photo_public_id"],
                name="photo_file_del_public_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"BeerPhotoFileDeletion({self.pk})"


class PhotoContest(models.Model):
    """One biweekly FotoPivař photo contest round.

    Rounds are DETERMINISTIC 14-day UTC windows anchored at the
    ``PHOTO_CONTEST_EPOCH`` setting — ``period_start`` is unique, so a lazy
    ``get_or_create`` from any request or worker tick converges on one row per
    window (see :func:`pubs.photo_contest.current_photo_contest`). The
    ``advance_photo_contests`` worker command closes ended rounds (ranking the
    top 3 and paying XP) and opens the next one.
    """

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    period_start = models.DateTimeField(unique=True)
    period_end = models.DateTimeField()
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Photo contest"
        verbose_name_plural = "Photo contests"
        ordering = ["-period_start"]

    def __str__(self) -> str:
        return f"PhotoContest({self.period_start:%Y-%m-%d} [{self.status}])"


class PhotoContestEntry(models.Model):
    """One entry (a photo of the account's own) in one contest round.

    An account may enter several photos per round. Released clients that
    assume a single entry still get replace semantics from the API.

    ``final_votes`` is stamped for every entry at close time and ``final_rank``
    for the top 3, making them the DURABLE results record. The entry row itself
    still CASCADEs away if the user later deletes the photo or account (the
    monotonic ``photo_contest_wins_count`` counter is never decremented).
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    contest = models.ForeignKey(
        PhotoContest,
        on_delete=models.CASCADE,
        related_name="entries",
    )
    photo = models.ForeignKey(
        BeerPhoto,
        on_delete=models.CASCADE,
        related_name="contest_entries",
    )
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="photo_contest_entries",
    )
    final_rank = models.PositiveSmallIntegerField(null=True, blank=True)
    final_votes = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Photo contest entry"
        verbose_name_plural = "Photo contest entries"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["contest", "photo"],
                name="unique_photo_contest_entry_per_photo",
            ),
        ]
        indexes = [
            models.Index(fields=["contest", "created_at"]),
            models.Index(fields=["contest", "account"], name="pubs_contest_entry_acct_idx"),
        ]

    def __str__(self) -> str:
        return f"PhotoContestEntry({self.account_id} -> {self.contest_id})"


class PhotoContestVote(models.Model):
    """One account's "runda" (vote) on one contest entry.

    Unique on (entry, voter): a voter may give a runda to any number of
    entries, at most one each. Released clients still get the old single,
    movable vote through POST /v1/photo-contest/vote.
    """

    contest = models.ForeignKey(
        PhotoContest,
        on_delete=models.CASCADE,
        related_name="votes",
    )
    entry = models.ForeignKey(
        PhotoContestEntry,
        on_delete=models.CASCADE,
        related_name="votes",
    )
    voter = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="photo_contest_votes",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Photo contest vote"
        verbose_name_plural = "Photo contest votes"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["entry", "voter"],
                name="unique_photo_contest_vote_per_entry_voter",
            )
        ]
        indexes = [
            models.Index(fields=["entry"]),
            models.Index(fields=["contest", "voter"], name="pubs_contest_vote_voter_idx"),
        ]

    def __str__(self) -> str:
        return f"PhotoContestVote({self.voter_id} -> {self.entry_id})"


class EmailCredential(models.Model):
    """Email + password credential for an Account (0 or 1 per account).

    ``password`` holds a Django password-hash string (Argon2 via
    make_password/check_password). ``email`` is stored normalized (lowercased,
    stripped) and is globally unique so one email maps to one account.
    """

    account = models.OneToOneField(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="email_credential",
    )
    email = models.EmailField(
        unique=True,
        help_text="Normalized (lowercase) login email; globally unique.",
    )
    password = models.CharField(
        max_length=128,
        help_text="Django password-hash string (Argon2).",
    )
    email_verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Email credential"
        verbose_name_plural = "Email credentials"

    def __str__(self) -> str:
        verified = "verified" if self.email_verified else "unverified"
        return f"EmailCredential({self.email} — {verified})"


class AuthIdentity(models.Model):
    """A linked social sign-in provider (Google / Apple) for an Account.

    One row per linked provider. ``subject`` is the provider's stable ``sub``
    claim — the ONLY reliable join key (email is mutable / may be an Apple private
    relay). ``UniqueConstraint(provider, subject)`` guarantees one social identity
    maps to exactly one account; ``UniqueConstraint(account, provider)`` keeps it
    to one identity per provider per account.
    """

    class Provider(models.TextChoices):
        GOOGLE = "google", "Google"
        APPLE = "apple", "Apple"

    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="identities",
    )
    provider = models.CharField(max_length=20, choices=Provider.choices, db_index=True)
    subject = models.CharField(
        max_length=255,
        help_text="Provider 'sub' claim — the stable per-provider user id.",
    )
    email = models.EmailField(
        blank=True,
        default="",
        help_text="Email asserted by the provider at link time (snapshot).",
    )
    apple_refresh_token = models.CharField(
        max_length=512,
        blank=True,
        default="",
        help_text="Apple refresh token, stored so the token can be revoked at "
        "account deletion (Apple requires revocation). Empty for Google.",
    )
    apple_client_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Apple client_id the refresh token was issued to; revoke must use the "
        "same one. Empty means APPLE_CLIENT_ID (the app).",
    )
    apple_team_id = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_default="",
        help_text="Apple developer team the subject belongs to. Empty means nobody has "
        "recorded it yet, i.e. the team in APPLE_TEAM_ID before any app transfer.",
    )
    apple_transfer_subject = models.CharField(
        max_length=255,
        blank=True,
        default="",
        db_default="",
        help_text="Apple transfer identifier that carries this person to another team. "
        "Cleared once a refresh token from that team is stored.",
    )
    apple_transfer_team_id = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_default="",
        help_text="Apple developer team the transfer identifier was generated for.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Auth identity"
        verbose_name_plural = "Auth identities"
        constraints = [
            models.UniqueConstraint(fields=["provider", "subject"], name="uniq_provider_subject"),
            models.UniqueConstraint(fields=["account", "provider"], name="uniq_account_provider"),
        ]

    def __str__(self) -> str:
        return f"AuthIdentity({self.provider}:{self.subject} → account {self.account_id})"


class OneTimeToken(models.Model):
    """Single-use, hashed, TTL'd token for email verification & password reset.

    The raw token is emailed to the user (as a deep link and a manual-entry code)
    and only its SHA-256 digest is stored. It is single-use (``used_at``) and
    expires (``expires_at``). Distinct from AuthToken (different lifetime/threat
    model) — never reuse one as a session token.
    """

    class Purpose(models.TextChoices):
        VERIFY_EMAIL = "verify_email", "Verify email"
        RESET_PASSWORD = "reset_password", "Reset password"
        DELETE_ACCOUNT = "delete_account", "Delete account"

    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.CASCADE,
        related_name="one_time_tokens",
    )
    purpose = models.CharField(max_length=20, choices=Purpose.choices)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "One-time token"
        verbose_name_plural = "One-time tokens"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        state = "used" if self.used_at else "pending"
        return f"OneTimeToken({self.purpose} — {state})"


class PubReport(models.Model):
    """
    A user report that a Mapy.cz result should be hidden from the compass.

    Reports are keyed by the same geohash-8 cell used by PubHours so the mobile
    app can filter future Mapy.cz search results without depending solely on a
    provider-specific id. The original Mapy id is also stored when available for
    stricter matching and auditability.
    """

    class Reason(models.TextChoices):
        CLOSED = "closed", "Zavřeno / už nefunguje"
        NOT_PUB = "not_pub", "Není hospoda"

    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pub_reports",
        verbose_name="Nahlásil",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of the reported place coordinates.",
        verbose_name="Klíč místa (technické)",
    )
    external_id = models.CharField(
        max_length=128,
        blank=True,
        null=True,
        db_index=True,
        help_text="Client-side provider id, e.g. Mapy.cz item id.",
        verbose_name="ID u poskytovatele mapy (technické)",
    )
    name = models.CharField(max_length=255, verbose_name="Název")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.CharField(max_length=128, blank=True, null=True, verbose_name="Město")
    address = models.CharField(max_length=255, blank=True, null=True, verbose_name="Adresa")
    reason = models.CharField(max_length=16, choices=Reason.choices, db_index=True, verbose_name="Důvod")
    active = models.BooleanField(
        default=True,
        db_index=True,
        help_text="Inactive reports are retained for audit but no longer hide the place.",
        verbose_name="Aktivní",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "nahlášená hospoda"
        verbose_name_plural = "nahlášené hospody"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["active", "lat", "lng"], name="pub_report_geo_idx"),
            models.Index(
                fields=["cache_key", "active", "account"],
                name="pub_report_quorum_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "cache_key", "reason"],
                name="unique_pub_report_per_account_key_reason",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name}: {self.get_reason_display()}"


class PubNameCorrection(models.Model):
    """
    A community-submitted correction for a pub's public display name.

    Corrections are keyed to the same geohash-8 physical-place identity used by
    the rest of the pub data model, with an optional provider id for audit and
    stricter matching. The original upstream/user-added name is preserved so the
    admin can understand what was corrected.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pub_name_corrections",
        help_text="The account that submitted this name correction.",
        verbose_name="Navrhl",
    )
    client_id = models.UUIDField(
        db_index=True,
        help_text="Client-generated UUID; idempotency key for offline retries.",
        verbose_name="ID z appky (technické)",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of the corrected place coordinates.",
        verbose_name="Klíč místa (technické)",
    )
    external_id = models.CharField(
        max_length=128,
        blank=True,
        null=True,
        db_index=True,
        help_text="Client-side provider id, e.g. Mapy.cz item id.",
        verbose_name="ID u poskytovatele mapy (technické)",
    )
    original_name = models.CharField(max_length=255, verbose_name="Původní název")
    suggested_name = models.CharField(max_length=255, verbose_name="Navržený název")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.CharField(max_length=128, blank=True, null=True, verbose_name="Město")
    address = models.CharField(max_length=255, blank=True, null=True, verbose_name="Adresa")
    active = models.BooleanField(
        default=True,
        db_index=True,
        help_text="Inactive corrections are retained for audit but no longer rename /v1/pubs/near results.",
        verbose_name="Aktivní",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "oprava názvu"
        verbose_name_plural = "opravy názvů"
        ordering = ["-updated_at"]
        indexes = [
            models.Index(
                fields=["active", "cache_key", "updated_at"], name="pubname_active_key_upd_idx"
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_pub_name_correction_per_account_client_id",
            )
        ]

    def __str__(self) -> str:
        return f"{self.original_name} → {self.suggested_name}"


class UserAddedPub(models.Model):
    """
    A community-added pub that the normal Mapy.cz nearby search did not return.

    The row carries the same geohash-8 physical-place key as PubHours and
    PubCommunityData, so it participates in the rest of the app's per-pub data
    model. Rows go live immediately and are mixed into GET /v1/pubs/near on
    every request; they are intentionally NOT written into PubSearchCache, whose
    contents remain a cache of the upstream Mapy.cz source.

    Identity is (account, client_id), NOT the geohash cell: ``cache_key`` is only
    indexed (not unique), so two genuinely different pubs that happen to fall in
    the same ~38 m cell coexist rather than overwriting each other, and one
    account's submission can never silently overwrite another account's row.

    ``client_id`` gives the mobile retry queue idempotency: replaying the same
    submission for the same account returns the already-created row instead of
    creating duplicate side effects.
    """

    class LocationSource(models.TextChoices):
        USER_PIN = "user_pin", "Špendlík od uživatele"
        GOOGLE_GEOCODE = "google_geocode", "Dohledáno Googlem"

    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="added_pubs",
        help_text="The account that submitted this pub.",
        verbose_name="Přidal",
    )
    client_id = models.UUIDField(
        db_index=True,
        help_text="Client-generated UUID; idempotency key for offline retries.",
        verbose_name="ID z appky (technické)",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — ~38 m precision. Indexed but NOT "
        "unique: identity is (account, client_id), so two different pubs in the "
        "same cell coexist.",
        verbose_name="Klíč místa (technické)",
    )
    name = models.TextField(help_text="Pub name as submitted by the client.", verbose_name="Název")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    location_source = models.CharField(
        max_length=16,
        choices=LocationSource.choices,
        default=LocationSource.USER_PIN,
        help_text="Provenance of the stored coordinates.",
        verbose_name="Původ polohy",
    )
    google_place_id = models.CharField(max_length=256, blank=True, default="", verbose_name="Google Place ID (technické)")
    location_synced_at = models.DateTimeField(null=True, blank=True, verbose_name="Poloha ověřena")
    location_refresh_after = models.DateTimeField(null=True, blank=True, verbose_name="Ověřit polohu znovu po")
    city = models.TextField(blank=True, default="", verbose_name="Město")
    address = models.TextField(blank=True, default="", verbose_name="Adresa")
    active = models.BooleanField(
        default=True,
        db_index=True,
        help_text="Inactive rows are kept for audit but hidden from /v1/pubs/near.",
        verbose_name="Aktivní",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "přidaná hospoda"
        verbose_name_plural = "přidané hospody"
        ordering = ["-updated_at"]
        indexes = [
            # /v1/pubs/near filters active rows by a lat/lng bounding box; without
            # this composite index that is a full table scan on Postgres.
            models.Index(fields=["active", "lat", "lng"], name="addedpub_active_latlng_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_added_pub_per_account_client_id",
            )
        ]

    def __str__(self) -> str:
        return with_city(self.name, self.city)


class ReleaseNote(models.Model):
    """
    A user-facing "what's new" entry for one shipped app version.

    When the mobile app launches after an update, it fetches the note whose
    ``version`` matches the version it just updated to (the value shipped in
    app.config.ts) and shows it once in a popup. Content is authored in the
    Django admin: a ``title`` plus an ordered list of ``ReleaseNoteItem``
    highlights. A note is invisible to the app until ``is_published`` is set, so
    a release can be drafted ahead of time and flipped on when the build ships.
    """

    version = models.CharField(
        max_length=32,
        unique=True,
        db_index=True,
        help_text="App version this note describes, e.g. '1.2.0'. "
        "Must match the version shipped in the app's app.config.ts.",
        verbose_name="Verze",
    )
    title = models.CharField(
        max_length=120,
        # NOT lazy: this default is written into the Czech column at save time,
        # so a lazy proxy would store whatever language the admin was browsing in.
        default="Co je nového",
        help_text="Headline shown at the top of the popup.",
        verbose_name="Nadpis",
    )
    title_en = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text=(
            "English headline. Blank means this note has no English copy and the "
            "app hides the popup for English users.",
        ),
        verbose_name="Nadpis anglicky",
    )
    is_published = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Only published notes are returned to the app. Leave off to draft.",
        verbose_name="Zveřejněno",
    )
    published_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Set automatically the first time the note is published.",
        verbose_name="Datum zveřejnění",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "co je nového"
        verbose_name_plural = "co je nového"
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        # Stamp the publish date once, the first time the note goes live. Kept
        # idempotent so toggling is_published off and on again preserves the
        # original date.
        if self.is_published and self.published_at is None:
            self.published_at = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.version}: {self.title}"


class ReleaseNoteItem(models.Model):
    """A single highlight bullet inside a ReleaseNote, shown as one row."""

    release_note = models.ForeignKey(
        ReleaseNote,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="Co je nového",
    )
    icon = models.CharField(
        max_length=8,
        blank=True,
        default="",
        help_text="Optional emoji shown before the text, e.g. '🍺'.",
        verbose_name="Ikona",
    )
    text = models.CharField(
        max_length=280,
        help_text="One change in plain Czech, e.g. 'Přidali jsme otevírací dobu hospod.'",
        verbose_name="Text",
    )
    text_en = models.CharField(
        max_length=280,
        blank=True,
        default="",
        help_text="The same change in English. Blank means no English copy for this bullet.",
        verbose_name="Text anglicky",
    )
    order = models.PositiveIntegerField(
        default=0,
        help_text="Lower numbers appear first.",
        verbose_name="Pořadí",
    )

    class Meta:
        verbose_name = "novinka"
        verbose_name_plural = "novinky"
        ordering = ["order", "id"]

    def __str__(self) -> str:
        return f"{self.icon} {self.text}".strip()


class FeedbackReport(models.Model):
    """
    An in-app feedback / bug report submitted by a user from the mobile app.

    Keyed by (account, client_id): the client generates a UUID per submission and
    re-POSTs it verbatim on offline retries, so the unique constraint lets the
    endpoint update_or_create the same row instead of duplicating it.
    """

    class Category(models.TextChoices):
        BUG = "bug", "Chyba"
        IDEA = "idea", "Nápad"
        OTHER = "other", "Jiné"

    class ContactType(models.TextChoices):
        EMAIL = "email", "E-mail"
        INSTAGRAM = "instagram", "Instagram"

    class Status(models.TextChoices):
        NEW = "new", "Nová"
        TRIAGED = "triaged", "Rozpracovaná"
        RESOLVED = "resolved", "Vyřešená"

    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="feedback_reports",
        verbose_name="Účet",
    )
    client_id = models.UUIDField(
        help_text="Client-generated UUID; idempotency key for offline retries.",
        verbose_name="ID z appky (technické)",
    )
    category = models.CharField(
        max_length=16,
        choices=Category.choices,
        db_index=True,
        verbose_name="Typ",
    )
    message = models.TextField(max_length=4000, verbose_name="Zpráva")
    contact_type = models.CharField(
        max_length=16,
        choices=ContactType.choices,
        blank=True,
        default="",
        help_text="How the user wants to be reached; empty = no contact given.",
        verbose_name="Typ kontaktu",
    )
    contact = models.CharField(
        max_length=254,
        blank=True,
        default="",
        help_text="E-mail address or bare Instagram handle (no leading '@').",
        verbose_name="Kontakt",
    )
    app_version = models.CharField(max_length=64, blank=True, default="", verbose_name="Verze appky")
    platform = models.CharField(max_length=32, blank=True, default="", verbose_name="Platforma")
    os_version = models.CharField(max_length=64, blank=True, default="", verbose_name="Verze systému")
    attachment = models.ImageField(
        upload_to=feedback_attachment_path,
        blank=True,
        default="",
        max_length=255,
        help_text="Optional support screenshot/photo, re-encoded to WebP with metadata stripped.",
        verbose_name="Příloha",
    )
    attachment_url = models.URLField(
        blank=True,
        default="",
        help_text="Absolute media URL captured at upload time for the Linear issue link.",
        verbose_name="Odkaz na přílohu",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.NEW,
        db_index=True,
        verbose_name="Stav",
    )

    # ---------- Linear sync prep (filled in by sync_feedback_linear) ----------
    linear_issue_id = models.CharField(max_length=64, blank=True, default="", verbose_name="Úkol v Linearu (technické)")
    linear_issue_url = models.URLField(blank=True, default="", verbose_name="Odkaz do Linearu")
    linear_synced_at = models.DateTimeField(null=True, blank=True, verbose_name="Odesláno do Linearu")

    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "zpětná vazba"
        verbose_name_plural = "zpětná vazba"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["created_at"], name="feedbackrep_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_feedback_per_account_client_id",
            )
        ]

    def __str__(self) -> str:
        return f"{self.get_category_display()}: {clip(self.message)}"


class ContentReport(models.Model):
    """
    A user report for abusive public profile content.

    This covers the first-abuse case once profiles become public: offensive
    nicknames, avatars or profile content can be reported by any signed-in
    account, triaged in Django admin, and acted on by hiding the profile or
    clearing the offending fields.
    """

    class Reason(models.TextChoices):
        INAPPROPRIATE_NICKNAME = "inappropriate_nickname", "Nevhodná přezdívka"
        INAPPROPRIATE_AVATAR = "inappropriate_avatar", "Nevhodná profilovka"
        # Additive (photo diary / FotoPivař): a reported beer photo.
        INAPPROPRIATE_PHOTO = "inappropriate_photo", "Nevhodná fotka"
        # Additive (public Tour de pub): a reported title or challenge.
        INAPPROPRIATE_TOUR = "inappropriate_tour", "Nevhodná túra"
        IMPERSONATION = "impersonation", "Vydává se za někoho"
        SPAM = "spam", "Spam"
        OTHER = "other", "Jiné"

    class Status(models.TextChoices):
        NEW = "new", "Nové"
        TRIAGED = "triaged", "Rozpracované"
        ACTIONED = "actioned", "Vyřešené zásahem"
        DISMISSED = "dismissed", "Zamítnuté"

    reporter = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="content_reports_made",
        verbose_name="Nahlásil",
    )
    target_account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="content_reports_received",
        verbose_name="Nahlášený účet",
    )
    reason = models.CharField(max_length=32, choices=Reason.choices, db_index=True, verbose_name="Důvod")
    comment = models.TextField(max_length=1000, blank=True, default="", verbose_name="Komentář")
    target_snapshot = models.JSONField(
        default=dict,
        blank=True,
        help_text="Nickname/display/avatar/is_public snapshot at report time.",
        verbose_name="Profil při nahlášení",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.NEW,
        db_index=True,
        verbose_name="Stav",
    )
    moderator_note = models.TextField(blank=True, default="", verbose_name="Poznámka moderátora")
    actioned_at = models.DateTimeField(null=True, blank=True, verbose_name="Vyřešeno")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "nahlášený obsah"
        verbose_name_plural = "nahlášený obsah"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["created_at"], name="contentrep_created_idx"),
            models.Index(fields=["target_account", "status", "created_at"]),
            models.Index(fields=["reporter", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.get_reason_display()}: {account_label(self, 'target_account')}"


class ClientEvent(models.Model):
    """
    Privacy-safe client-side diagnostic / usage event.

    The mobile app sends only a small whitelist of app lifecycle, coarse screen,
    counter usage, error, API failure and distance-summary events. It never sends
    bearer tokens, request payloads, GPS points, routes, pub names, beer names,
    feedback text or contact details. ``context`` is sanitized server-side before
    storage.
    """

    class Severity(models.TextChoices):
        INFO = "info", "Info"
        WARNING = "warning", "Varování"
        ERROR = "error", "Chyba"

    class Event(models.TextChoices):
        APP_OPEN = "app_open", "Appka otevřena"
        APP_FOREGROUND = "app_foreground", "Návrat do appky"
        SCREEN_VIEWED = "screen_viewed", "Zobrazená obrazovka"
        UI_INTERACTION = "ui_interaction", "Klepnutí v appce"
        WALKING_DISTANCE = "walking_distance", "Nachozená vzdálenost"
        COUNTER_TAB_OPENED = "counter_tab_opened", "Otevřené počítadlo"
        COUNTER_SESSION_STARTED = "counter_session_started", "Počítadlo spuštěno"
        COUNTER_SESSION_CLOSED = "counter_session_closed", "Počítadlo ukončeno"
        COUNTER_SESSION_RESUMED = "counter_session_resumed", "Počítadlo obnoveno"
        DRINK_ADDED = "drink_added", "Pivo přidáno"
        DRINK_REMOVED = "drink_removed", "Pivo odebráno"
        DRINK_SYNCED = "drink_synced", "Pivo odesláno"
        DRINK_SYNC_FAILED = "drink_sync_failed", "Pivo se nepodařilo odeslat"
        RATING_SYNCED = "rating_synced", "Hodnocení odesláno"
        RATING_SYNC_FAILED = "rating_sync_failed", "Hodnocení se nepodařilo odeslat"
        VISIT_SYNCED = "visit_synced", "Návštěva odeslána"
        VISIT_SYNC_FAILED = "visit_sync_failed", "Návštěvu se nepodařilo odeslat"
        BEER_FORM_OPENED = "beer_form_opened", "Otevřený formulář piva"
        BEER_FORM_SCAN_OPENED = "beer_form_scan_opened", "Otevřený sken ve formuláři piva"
        BEER_PRICE_ADDED = "beer_price_added", "Přidaná cena piva"
        COUNTER_RETURNED_SAME_DAY = "counter_returned_same_day", "Návrat k počítadlu týž den"
        COUNTER_RETURNED_LATER = "counter_returned_later", "Návrat k počítadlu později"
        CONSOLE_WARN = "console_warn", "Varování v konzoli"
        CONSOLE_ERROR = "console_error", "Chyba v konzoli"
        UNHANDLED_ERROR = "unhandled_error", "Neošetřená chyba"
        API_FAILURE = "api_failure", "Chyba API"
        AMENITY_VOTED = "amenity_voted", "Hlas o vybavení"
        AMENITY_VOTE_SYNCED = "amenity_vote_synced", "Hlas o vybavení odeslán"
        AMENITY_VOTE_FAILED = "amenity_vote_failed", "Hlas o vybavení se nepodařilo odeslat"
        LEADERBOARDS_OPENED = "leaderboards_opened", "Otevřené žebříčky"
        ONBOARDING_STARTED = "onboarding_started", "Úvod spuštěn"
        ONBOARDING_AUTH_OPENED = "onboarding_auth_opened", "Přihlášení z úvodu"
        ONBOARDING_COMPLETED = "onboarding_completed", "Úvod dokončen"
        ONBOARDING_SKIPPED = "onboarding_skipped", "Úvod přeskočen"

    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="client_events",
        help_text="Anonymous account when the app had a valid token; null for unauthenticated telemetry.",
        verbose_name="Účet",
    )
    event = models.CharField(max_length=64, choices=Event.choices, db_index=True, verbose_name="Událost")
    severity = models.CharField(
        max_length=16,
        choices=Severity.choices,
        default=Severity.INFO,
        db_index=True,
        verbose_name="Závažnost",
    )
    message = models.CharField(max_length=300, blank=True, default="", verbose_name="Zpráva")
    context = models.JSONField(default=dict, blank=True, verbose_name="Kontext")
    app_version = models.CharField(max_length=64, blank=True, default="", db_index=True, verbose_name="Verze appky")
    platform = models.CharField(max_length=32, blank=True, default="", db_index=True, verbose_name="Platforma")
    os_version = models.CharField(max_length=64, blank=True, default="", verbose_name="Verze systému")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="Vytvořeno")

    class Meta:
        verbose_name = "událost z appky"
        verbose_name_plural = "události z appky"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["event", "created_at"]),
            models.Index(fields=["severity", "created_at"]),
            models.Index(fields=["account", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.get_event_display()}, {czech_moment(self.created_at)}"


class AccountUsageStats(models.Model):
    """
    Aggregated usage counters for one anonymous account.

    This is the admin/query-friendly layer for product statistics:
    app-open counts, active users and distance leaderboards. The distance value
    is reported by the app as meter increments only; no GPS coordinates or route
    history are stored here.
    """

    account = models.OneToOneField(
        Account,
        on_delete=models.CASCADE,
        related_name="usage_stats",
        verbose_name="Účet",
    )
    app_open_count = models.PositiveIntegerField(default=0, db_index=True, verbose_name="Otevření appky")
    app_foreground_count = models.PositiveIntegerField(default=0, verbose_name="Návraty do appky")
    walked_distance_m = models.PositiveIntegerField(default=0, db_index=True, verbose_name="Nachozeno (m)")
    client_warning_count = models.PositiveIntegerField(default=0, verbose_name="Varování v appce")
    client_error_count = models.PositiveIntegerField(default=0, verbose_name="Chyby v appce")
    api_failure_count = models.PositiveIntegerField(default=0, verbose_name="Chyby API")
    # --- Mapér gamification ("Zmapuj hospodu", §7.2) ---
    # Server-authoritative XP + counters, stored here (NOT on the hot Account row)
    # and incremented with F() inside the vote transaction. level/title/progress are
    # derived on read (pure function of mapper_xp), not stored. mapper_xp is indexed
    # against the future Mapér leaderboard (distance-leaderboard precedent).
    #
    # LIFETIME-ACHIEVEMENT MODEL (Google Local Guides precedent): every field below
    # is MONOTONIC — it counts what the account has EVER done and is NEVER
    # decremented. Retracting a vote corrects only the public PubAmenity aggregate
    # (the current truth about a pub); it never claws back XP or these counters.
    # Do NOT add a decrement on the retract/delete paths — the durable AmenityXpLedger
    # / AccountPubCompletion markers already make re-farming impossible, and a number
    # that drops when a user fixes their own mistake is a deliberate non-goal (§7.3).
    mapper_xp = models.PositiveIntegerField(default=0, db_index=True, verbose_name="Mapér XP")
    # Pivař is a separate monotonic XP ladder for drink-diary documentation.
    # It is F()-incremented in the same transaction as the source row; level and
    # title are derived on read. Deletes intentionally never claw XP back.
    pivar_xp = models.PositiveIntegerField(default=0, db_index=True, verbose_name="Pivař XP")
    # Distinct pubs (cache_keys) the account has EVER cast an amenity vote on.
    mapped_pubs_count = models.PositiveIntegerField(default=0, verbose_name="Zmapované hospody")
    # Times this account was the FIRST mapper of a (pub, amenity) aggregate.
    first_mapper_count = models.PositiveIntegerField(default=0, verbose_name="Zmapováno jako první")
    # Total amenity vote rows this account has ever paid first-fact XP on.
    amenity_votes_count = models.PositiveIntegerField(default=0, verbose_name="Hlasy o vybavení")
    # Pubs this account's votes brought to 100% completeness (one-time per pub).
    completed_pubs_count = models.PositiveIntegerField(default=0, verbose_name="Dokončené hospody")
    # FotoPivař contest rounds this account has WON (rank 1 at close). Monotonic
    # like every counter above: a later photo/entry/account cleanup never
    # decrements it (the "FotoPivař" badge is a lifetime achievement).
    photo_contest_wins_count = models.PositiveIntegerField(default=0, verbose_name="Výhry ve fotosoutěži")
    last_app_open_at = models.DateTimeField(null=True, blank=True, db_index=True, verbose_name="Naposledy otevřeno")
    last_event_at = models.DateTimeField(null=True, blank=True, db_index=True, verbose_name="Poslední událost")
    last_app_version = models.CharField(max_length=64, blank=True, default="", verbose_name="Poslední verze appky")
    last_platform = models.CharField(max_length=32, blank=True, default="", verbose_name="Poslední platforma")
    last_os_version = models.CharField(max_length=64, blank=True, default="", verbose_name="Poslední verze systému")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "používání appky"
        verbose_name_plural = "používání appky"
        ordering = ["-walked_distance_m", "-app_open_count"]

    @property
    def walked_distance_km(self) -> float:
        return round(self.walked_distance_m / 1000, 2)

    def __str__(self) -> str:
        return account_label(self)


class PubCommunityData(models.Model):
    """
    Community-contributed opening hours and beers-on-tap for one pub.

    Holds the CURRENT community state per pub: one row per geohash-8 cell and
    normalized name, so two pubs in one ~38 m cell keep their own hours and
    menu. Contributions go live immediately — this
    row is upserted on every submission — and full history is kept in
    PubContributionLog for audit / revert. Community opening hours TAKE
    PRECEDENCE over the firmy.cz-derived PubHours in the /v1/pub-hours read path.

    ``hours_json`` is the structured weekly form the client submits and prefills
    its form from. ``opening_hours_raw`` is the OSM grammar string derived from
    it so the existing is_open evaluator works unchanged.
    """

    # ---------- identity ----------
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — ~38 m precision; matches PubHours.cache_key.",
        verbose_name="Klíč místa (technické)",
    )
    name = models.CharField(max_length=255, verbose_name="Hospoda")
    name_key = models.CharField(max_length=255, verbose_name="Klíč názvu (technické)")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.CharField(max_length=128, blank=True, null=True, verbose_name="Město")
    external_id = models.CharField(
        max_length=128,
        blank=True,
        null=True,
        db_index=True,
        help_text="Client-side provider id, e.g. Mapy.cz item id.",
        verbose_name="ID u poskytovatele mapy (technické)",
    )

    # ---------- opening hours ----------
    hours_json = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "Structured weekly hours as submitted: "
            '{"mo": [["11:00","23:00"]], "tu": [], ...} — all 7 keys '
            "mo/tu/we/th/fr/sa/su; an empty list means closed that day. "
            "None means no community hours have been contributed yet.",
        ),
        verbose_name="Otevírací doba",
    )
    opening_hours_raw = models.TextField(
        blank=True,
        default="",
        help_text="OSM opening_hours grammar string derived from hours_json.",
        verbose_name="Otevírací doba (zápis OSM)",
    )

    # ---------- beers on tap ----------
    beers = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            'List of beers on tap: [{"name": str, "price_czk": int|null, "volume_ml": int|null}].',
        ),
        verbose_name="Piva na čepu",
    )
    historical_beers = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Previously confirmed beers that are no longer on the current tap list. "
            "Kept separately so released clients can continue reading `beers` as the "
            "current menu.",
        ),
        verbose_name="Dřív na čepu",
    )
    beer_menu_rotates = models.BooleanField(
        default=False,
        help_text=(
            "Whether the pub intentionally changes its taps instead of keeping a "
            "regular beer menu. The stored beers remain the latest confirmed snapshot.",
        ),
        verbose_name="Střídá piva",
    )

    # ---------- contributor / timestamps ----------
    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="community_data",
        help_text="The most recent contributor.",
        verbose_name="Naposledy upravil",
    )
    hours_updated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When opening hours were last contributed (None = never).",
        verbose_name="Otevírací doba upravena",
    )
    beers_updated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the beer list was last contributed (None = never).",
        verbose_name="Piva upravena",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "komunitní data hospody"
        verbose_name_plural = "komunitní data"
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "name_key"], name="unique_pub_community_identity"
            )
        ]

    def __str__(self) -> str:
        return with_city(self.name, self.city)

    def save(self, *args, **kwargs) -> None:
        self.name_key = normalize_pub_name(self.name)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "name" in update_fields:
            kwargs["update_fields"] = {*update_fields, "name_key"}
        super().save(*args, **kwargs)


class PubExternalBeerMenu(models.Model):
    """Reviewed third-party beer menu used only when no user menu exists.

    This stays separate from ``PubCommunityData`` so imported prices cannot be
    mistaken for a user contribution, award XP, or overwrite a menu confirmed
    in the app.  The API read path applies that precedence rule.
    """

    class Source(models.TextChoices):
        PIVAROVA_MAPA = "pivarova_mapa", gettext_lazy("Pivařova mapa")

    cache_key = models.CharField(max_length=12, db_index=True, verbose_name="Klíč místa (technické)")
    name = models.CharField(max_length=255, verbose_name="Hospoda")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.CharField(max_length=128, blank=True, default="", verbose_name="Město")
    source = models.CharField(max_length=32, choices=Source.choices, db_index=True, verbose_name="Zdroj")
    source_id = models.CharField(max_length=128, verbose_name="ID u zdroje (technické)")
    source_url = models.URLField(max_length=500, verbose_name="Odkaz na zdroj")
    beers = models.JSONField(
        default=list,
        help_text='Reviewed fallback rows: [{"name": str, "price_czk": number, "volume_ml": int}].',
        verbose_name="Piva",
    )
    verified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Newest source verification timestamp represented by this snapshot.",
        verbose_name="Ověřeno",
    )
    fetched_at = models.DateTimeField(default=timezone.now, verbose_name="Staženo")
    active = models.BooleanField(default=True, db_index=True, verbose_name="Aktivní")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "source_id"], name="unique_external_beer_menu_source"
            )
        ]
        indexes = [models.Index(fields=["cache_key", "active"])]
        verbose_name = "nápojový lístek"
        verbose_name_plural = "nápojové lístky"

    def __str__(self) -> str:
        return with_city(self.name, self.city)


class PubPriceIndex(models.Model):
    """Queryable reference beer price for one geohash-backed pub identity."""

    class Source(models.TextChoices):
        COMMUNITY = "community", "Community menu"
        DRINK = "drink", "Drink log"
        EXTERNAL = "external", "External menu"

    cache_key = models.CharField(
        max_length=12,
        unique=True,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — matches PubCommunityData.cache_key.",
    )
    name = models.TextField(help_text="Pub name used as the collision guard on reads.")
    lat = models.FloatField()
    lng = models.FloatField()
    city = models.TextField(blank=True, default="")
    external_id = models.TextField(blank=True, default="")
    price_czk = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(1000)]
    )
    volume_ml = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="Unknown volume is stored as null and presented as the Czech 500 ml default.",
    )
    observed_at = models.DateTimeField(db_index=True)
    source = models.CharField(max_length=16, choices=Source.choices)
    active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pub Price Index"
        verbose_name_plural = "Pub Price Indexes"
        ordering = ["-observed_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(price_czk__gte=1, price_czk__lte=1000),
                name="pub_price_index_valid_price",
            ),
            models.CheckConstraint(
                condition=Q(volume_ml__isnull=True) | Q(volume_ml__gte=1),
                name="pub_price_index_valid_volume",
            ),
        ]
        indexes = [
            models.Index(fields=["cache_key", "active"]),
            models.Index(fields=["active", "lat", "lng"]),
        ]

    def __str__(self) -> str:
        return f"{self.price_czk} CZK @ {self.name} [{self.cache_key}]"


class PubPriceSnapshot(models.Model):
    """One day's public beer price map, served as is by the /ceny page."""

    day = models.DateField(unique=True)
    computed_at = models.DateTimeField()
    data = models.JSONField()
    og_image_cs = models.BinaryField()
    og_image_en = models.BinaryField()

    class Meta:
        ordering = ["-day"]

    def __str__(self) -> str:
        return f"Pub price snapshot {self.day}"


class BeerPage(models.Model):
    """One public page of na-pivo.cz/pivo, served as is from the newest daily run.

    The daily run replaces every row, so a beer that drops under the threshold
    loses its page the same day. The list of all beers is the row with an empty key.
    """

    class Kind(models.TextChoices):
        LIST = "list", "List of beers"
        BEER = "beer", "Beer"
        BRAND = "brand", "Brand"

    kind = models.CharField(max_length=8, choices=Kind.choices)
    key = models.SlugField(max_length=100, blank=True)
    day = models.DateField()
    data = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "key"], name="unique_beer_page"),
        ]

    def __str__(self) -> str:
        return f"Beer page {self.kind} {self.key} ({self.day})"


class BeerBrand(models.Model):
    """
    Canonical beer brand used for suggestions and brand-level pub filtering.

    User-entered beer rows stay free-text in PubCommunityData.beers because
    people often type product details ("Gambrinus 10", "Radegast Ryze hořká").
    This lookup provides the stable brand key that the backend can attach to
    drink logs and the per-pub beer-brand index without making older clients
    understand a new schema.
    """

    key = models.SlugField(
        max_length=80,
        unique=True,
        db_index=True,
        help_text="Stable ASCII identifier, e.g. pilsner-urquell.",
        verbose_name="Klíč (technické)",
    )
    name = models.CharField(max_length=120, help_text="Canonical display name.", verbose_name="Název")
    aliases = models.JSONField(
        default=list,
        blank=True,
        help_text="Common typed aliases used for matching and suggestions.",
        verbose_name="Další názvy",
    )
    rank = models.PositiveSmallIntegerField(
        default=1000,
        db_index=True,
        help_text="Lower ranks appear earlier in suggestions.",
        verbose_name="Pořadí v nabídce",
    )
    source_label = models.CharField(max_length=160, blank=True, default="", verbose_name="Zdroj")
    source_url = models.URLField(max_length=500, blank=True, default="", verbose_name="Odkaz na zdroj")
    active = models.BooleanField(default=True, db_index=True, verbose_name="Aktivní")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "pivovar"
        verbose_name_plural = "pivovary"
        ordering = ["rank", "name"]

    def __str__(self) -> str:
        return self.name


class BeerProduct(models.Model):
    """
    Concrete beer under a brand, used for full-name suggestions.

    Examples: "Velkopopovický Kozel 11°", "Radegast Rázná 10°". Product
    suggestions fill the menu with the specific beer, while the linked
    BeerBrand remains the queryable parent for future brand-level pub filters.
    """

    key = models.SlugField(
        max_length=100,
        unique=True,
        db_index=True,
        help_text="Stable ASCII identifier, e.g. velkopopovicky-kozel-11.",
        verbose_name="Klíč (technické)",
    )
    brand = models.ForeignKey(
        BeerBrand,
        on_delete=models.CASCADE,
        related_name="products",
        verbose_name="Pivovar",
    )
    brand_key = models.SlugField(max_length=80, db_index=True, verbose_name="Klíč pivovaru (technické)")
    brand_name = models.CharField(max_length=120, verbose_name="Název pivovaru")
    name = models.CharField(max_length=160, help_text="Canonical beer product display name.", verbose_name="Název")
    aliases = models.JSONField(
        default=list,
        blank=True,
        help_text="Common typed aliases used for matching and suggestions.",
        verbose_name="Další názvy",
    )
    rank = models.PositiveSmallIntegerField(
        default=1000,
        db_index=True,
        help_text="Lower ranks appear earlier in suggestions.",
        verbose_name="Pořadí v nabídce",
    )
    source_label = models.CharField(max_length=160, blank=True, default="", verbose_name="Zdroj")
    source_url = models.URLField(max_length=500, blank=True, default="", verbose_name="Odkaz na zdroj")
    active = models.BooleanField(default=True, db_index=True, verbose_name="Aktivní")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "pivo"
        verbose_name_plural = "piva"
        ordering = ["rank", "name"]
        indexes = [
            models.Index(fields=["brand_key", "active"]),
        ]

    def __str__(self) -> str:
        return self.name


class BeerProductMergeAudit(models.Model):
    """Append-only audit record for an administrator-initiated product merge."""

    source_product_id = models.PositiveBigIntegerField(verbose_name="ID sloučeného piva (technické)")
    source_key = models.SlugField(max_length=100, unique=True, verbose_name="Klíč sloučeného piva (technické)")
    source_name = models.CharField(max_length=160, verbose_name="Sloučené pivo")
    target_product_id = models.PositiveBigIntegerField(verbose_name="ID cílového piva (technické)")
    target_key = models.SlugField(max_length=100, db_index=True, verbose_name="Klíč cílového piva (technické)")
    target_name = models.CharField(max_length=160, verbose_name="Cílové pivo")
    actor = models.CharField(max_length=160, blank=True, default="", verbose_name="Provedl")
    rewired = models.JSONField(default=dict, blank=True, verbose_name="Přepojené záznamy")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")

    class Meta:
        verbose_name = "sloučení piv"
        verbose_name_plural = "sloučení piv"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.source_name} → {self.target_name}"


class PubBeerBrand(models.Model):
    """
    Brand-level index of what beer brands are known to be served at a pub.

    This is deliberately separate from PubCommunityData.beers. The JSON menu is
    the user-facing current menu; this table is the queryable path for
    "show pubs that serve Pilsner Urquell" filtering.
    """

    class Source(models.TextChoices):
        COMMUNITY = "community", "Lístek od komunity"
        DRINK = "drink", "Vypité pivo"

    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — matches PubCommunityData.cache_key.",
        verbose_name="Klíč místa (technické)",
    )
    name = models.TextField(help_text="Pub name as submitted by the client.", verbose_name="Hospoda")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.TextField(blank=True, default="", verbose_name="Město")
    external_id = models.TextField(blank=True, default="", verbose_name="ID u poskytovatele mapy (technické)")
    brand = models.ForeignKey(
        BeerBrand,
        on_delete=models.CASCADE,
        related_name="pub_links",
        verbose_name="Pivovar",
    )
    brand_key = models.SlugField(max_length=80, db_index=True, verbose_name="Klíč pivovaru (technické)")
    brand_name = models.CharField(max_length=120, verbose_name="Název pivovaru")
    last_price_czk = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Poslední cena (Kč)")
    last_volume_ml = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Poslední objem (ml)")
    source = models.CharField(max_length=16, choices=Source.choices, verbose_name="Zdroj")
    active = models.BooleanField(default=True, db_index=True, verbose_name="Aktivní")
    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pub_beer_brands",
        verbose_name="Účet",
    )
    last_seen_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="Naposledy viděno")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "pivovar v hospodě"
        verbose_name_plural = "pivovary v hospodách"
        ordering = ["-last_seen_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "brand"],
                name="unique_pub_beer_brand",
            )
        ]
        indexes = [
            models.Index(fields=["brand_key", "active"]),
            models.Index(fields=["cache_key", "active"]),
        ]

    def __str__(self) -> str:
        return f"{self.brand_name}, {self.name}"


class PubBeerProduct(models.Model):
    """
    Product-level index of concrete beers known to be served at a pub.
    """

    class Source(models.TextChoices):
        COMMUNITY = "community", "Lístek od komunity"
        DRINK = "drink", "Vypité pivo"

    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — matches PubCommunityData.cache_key.",
        verbose_name="Klíč místa (technické)",
    )
    name = models.TextField(help_text="Pub name as submitted by the client.", verbose_name="Hospoda")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.TextField(blank=True, default="", verbose_name="Město")
    external_id = models.TextField(blank=True, default="", verbose_name="ID u poskytovatele mapy (technické)")
    brand = models.ForeignKey(
        BeerBrand,
        on_delete=models.CASCADE,
        related_name="pub_product_links",
        verbose_name="Pivovar",
    )
    product = models.ForeignKey(
        BeerProduct,
        on_delete=models.CASCADE,
        related_name="pub_links",
        verbose_name="Pivo",
    )
    brand_key = models.SlugField(max_length=80, db_index=True, verbose_name="Klíč pivovaru (technické)")
    brand_name = models.CharField(max_length=120, verbose_name="Název pivovaru")
    product_key = models.SlugField(max_length=100, db_index=True, verbose_name="Klíč piva (technické)")
    product_name = models.CharField(max_length=160, verbose_name="Název piva")
    last_price_czk = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Poslední cena (Kč)")
    last_volume_ml = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Poslední objem (ml)")
    source = models.CharField(max_length=16, choices=Source.choices, verbose_name="Zdroj")
    active = models.BooleanField(default=True, db_index=True, verbose_name="Aktivní")
    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pub_beer_products",
        verbose_name="Účet",
    )
    last_seen_at = models.DateTimeField(default=timezone.now, db_index=True, verbose_name="Naposledy viděno")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "pivo v hospodě"
        verbose_name_plural = "piva v hospodách"
        ordering = ["-last_seen_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "product"],
                name="unique_pub_beer_product",
            )
        ]
        indexes = [
            models.Index(fields=["brand_key", "active"]),
            models.Index(fields=["product_key", "active"]),
            models.Index(fields=["cache_key", "active"]),
        ]

    def __str__(self) -> str:
        return f"{self.product_name}, {self.name}"


class BeerWatch(models.Model):
    """A catalogue beer the account wants to hear about when a pub nearby starts serving it."""

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="beer_watches")
    product = models.ForeignKey(BeerProduct, on_delete=models.CASCADE, related_name="watches")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "product"], name="unique_beer_watch"),
        ]

    def __str__(self) -> str:
        return f"BeerWatch({self.account_id} -> {self.product_id})"


class BeerTapEvent(models.Model):
    """A beer that first appeared on a pub's community menu.

    Push outbox (``fanned_out_at``), the lasting "this beer was here already"
    marker, and the row the contributor's "helped N people" count hangs on.
    """

    cache_key = models.CharField(max_length=12)
    pub_name = models.TextField()
    lat = models.FloatField()
    lng = models.FloatField()
    product = models.ForeignKey(BeerProduct, on_delete=models.CASCADE, related_name="tap_events")
    contributor = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="beer_tap_events",
    )
    observed_at = models.DateTimeField()
    fanned_out_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cache_key", "product"], name="unique_beer_tap_event"),
        ]
        indexes = [models.Index(fields=["fanned_out_at", "observed_at"])]

    def __str__(self) -> str:
        return f"BeerTapEvent({self.product_id} @ {self.cache_key})"


class BeerWatchPush(models.Model):
    """One beer-watch push per account and Prague day; the unique key is the daily cap."""

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="beer_watch_pushes")
    event = models.ForeignKey(BeerTapEvent, on_delete=models.CASCADE, related_name="pushes")
    local_date = models.DateField()
    sent_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["account", "local_date"], name="unique_beer_watch_push_per_day"
            ),
        ]


class BeerRanking(models.Model):
    """Hourly aggregate behind the national beer ranking and the global part of a beer page.

    Rebuilt by ``refresh_beer_ranking``. Each account counts once per beer, with
    its latest rating, so nothing here points back to a person.
    """

    product = models.OneToOneField(BeerProduct, on_delete=models.CASCADE, related_name="ranking")
    rating_avg = models.FloatField(null=True, blank=True)
    rating_count = models.PositiveIntegerField(default=0)
    # Raters per star, 5 down to 1.
    stars = models.JSONField(default=list, blank=True)
    tag_counts = models.JSONField(default=dict, blank=True)
    tagged_count = models.PositiveIntegerField(default=0)
    styles = models.JSONField(default=list, blank=True)
    # True once enough people agreed on the style; until then ``styles`` is guessed from the name.
    style_settled = models.BooleanField(default=False)
    # Czech degrees bucket: from the name, else what most people answered; "" when unknown.
    degree = models.CharField(max_length=6, blank=True, default="")
    rank = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    # Final rank of the previous ISO week, for the arrow next to the rank.
    last_week_rank = models.PositiveIntegerField(null=True, blank=True)
    week_start = models.DateField(null=True, blank=True)
    drunk_total = models.PositiveIntegerField(default=0)
    drinkers = models.PositiveIntegerField(default=0)
    drunk_week = models.PositiveIntegerField(default=0)
    # Place by drinks in the last 7 days, among beers someone drank then.
    drunk_rank = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    last_week_drunk_rank = models.PositiveIntegerField(null=True, blank=True)
    computed_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"BeerRanking({self.product_id}: {self.rank})"


class PubRanking(models.Model):
    """Hourly aggregate behind the pub ranking, one row per pub cell someone gave stars.

    Rebuilt by ``refresh_pub_ranking`` from ``PubRating.stars`` and ``tags``. Each
    account counts once per pub, so nothing here points back to a person.
    """

    cache_key = models.CharField(max_length=12, unique=True)
    name = models.TextField()
    # Town from the pub catalogue, one name per city ("Praha 2" counts as Praha); "" when unknown.
    city = models.CharField(max_length=128, blank=True, default="", db_index=True)
    lat = models.FloatField()
    lng = models.FloatField()
    rating_avg = models.FloatField(null=True, blank=True)
    rating_count = models.PositiveIntegerField(default=0)
    # Raters per star, 5 down to 1.
    stars = models.JSONField(default=list, blank=True)
    tag_counts = models.JSONField(default=dict, blank=True)
    top_tag = models.CharField(max_length=32, blank=True, default="")
    brand_name = models.CharField(max_length=120, blank=True, default="")
    rank = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    # Final rank of the previous ISO week, for the arrow next to the rank.
    last_week_rank = models.PositiveIntegerField(null=True, blank=True)
    week_start = models.DateField(null=True, blank=True)
    computed_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"PubRanking({self.cache_key}: {self.rank})"


class WrappedRank(models.Model):
    """Everyone's spread of one Pivní rok measure, behind shares like "top 5 % of 4 524".

    Rebuilt hourly by ``refresh_wrapped_ranks``. ``spread`` is ``[[value, people], ...]``,
    only how many people reached each value, so nothing here points back to a person.
    ``subject`` is the beer kind or pub cell of a per-beer or per-pub measure, "" otherwise.
    """

    year = models.PositiveSmallIntegerField()
    measure = models.CharField(max_length=16)
    subject = models.TextField(blank=True, default="")
    spread = models.JSONField(default=list)
    computed_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["year", "measure", "subject"], name="unique_wrapped_rank"),
        ]

    def __str__(self) -> str:
        return f"WrappedRank({self.year} {self.measure} {self.subject})"


class BeerYear(models.Model):
    """Everyone's year of beers behind the public page /pivni-rok-<year>, rebuilt by ``refresh_beer_year``.

    ``data`` holds only totals over many people (see ``pubs.beer_year``), never an account.
    """

    year = models.PositiveSmallIntegerField(unique=True)
    computed_at = models.DateTimeField()
    data = models.JSONField(null=True)

    def __str__(self) -> str:
        return f"BeerYear({self.year})"


class BeerStyleVote(models.Model):
    """One account's answer to "Jaké je to pivo?" for a catalogue beer: its kind and degrees.

    The majority wins once enough people agree, so a single careless tap changes
    nothing. ``unknown`` records "Nevím" and only stops the app asking again.
    """

    class Style(models.TextChoices):
        PALE = "pale", "Pale"
        AMBER = "amber", "Amber"
        DARK = "dark", "Dark"
        CRAFT = "craft", "Craft"
        OTHER = "other", "Other"
        UNKNOWN = "unknown", "Unknown"

    class Degree(models.TextChoices):
        NINE = "9", "9° or less"
        TEN = "10", "10°"
        ELEVEN = "11", "11°"
        TWELVE = "12", "12°"
        STRONG = "13plus", "13° or more"

    account = models.ForeignKey(
        "pubs.Account", on_delete=models.CASCADE, related_name="beer_style_votes"
    )
    product = models.ForeignKey(BeerProduct, on_delete=models.CASCADE, related_name="style_votes")
    style = models.CharField(max_length=8, choices=Style.choices, blank=True, default="")
    degree = models.CharField(max_length=6, choices=Degree.choices, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "product"], name="beer_style_vote_unique"),
        ]

    def __str__(self) -> str:
        return f"BeerStyleVote({self.account_id}, {self.product_id}: {self.style})"


class BeerRegionRanking(models.Model):
    """Hourly per-region slice of ``BeerRanking``: ratings and drinks at pubs in one kraj.

    Built by ``refresh_beer_ranking`` from the pub cell of each check-in and drink,
    so the region is where the beer was drunk, not where it is brewed.
    """

    product = models.ForeignKey(BeerProduct, on_delete=models.CASCADE, related_name="region_rankings")
    region = models.CharField(max_length=5, help_text="NUTS 3 code of the Czech region, e.g. CZ064.")
    rating_avg = models.FloatField(null=True, blank=True)
    rating_count = models.PositiveIntegerField(default=0)
    stars = models.JSONField(default=list, blank=True)
    rank = models.PositiveIntegerField(null=True, blank=True)
    drunk_total = models.PositiveIntegerField(default=0)
    computed_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["product", "region"], name="beer_region_ranking_unique"),
        ]
        indexes = [models.Index(fields=["region", "rank"])]

    def __str__(self) -> str:
        return f"BeerRegionRanking({self.product_id}, {self.region}: {self.rank})"


class DiaryRowQuerySet(models.QuerySet):
    """Every bulk write moves ``updated_at``, which GET ?since= syncs from."""

    def update(self, **kwargs):
        kwargs.setdefault("updated_at", timezone.now())
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        now = timezone.now()
        for obj in objs:
            obj.updated_at = now
        return super().bulk_update(objs, {*fields, "updated_at"}, batch_size=batch_size)


class DiaryRow(models.Model):
    """A private diary row the app syncs by changes since its last read."""

    updated_at = models.DateTimeField(auto_now=True, db_default=Now(), verbose_name="Upraveno")

    objects = DiaryRowQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if update_fields and "updated_at" not in update_fields:
            kwargs["update_fields"] = {*update_fields, "updated_at"}
        super().save(*args, **kwargs)


class DrinkLog(DiaryRow):
    """
    A single drink the user logged via the in-app counter.

    The mobile counter lets a user tally beers plus secondary soft drinks,
    shots, and wine. Drinks may be logged at a pub or in a non-pub context.
    Beer rows logged at pubs additionally community-source the pub's menu + prices (merged into
    ``PubCommunityData.beers`` — see ``DrinksView``); other categories remain
    private and never enter the beer catalogue. This row is the per-user,
    append-only record of one drink.

    Keyed by (account, client_id): the client generates a UUID per logged drink
    and re-POSTs it verbatim on offline retries, so the unique constraint lets
    the endpoint get_or_create the same row instead of duplicating it (and skip
    repeating the menu merge on replay). For pub rows, ``cache_key`` is the
    geohash-8 cell of (lat, lng) — computed server-side, matching
    PubCommunityData / PubHours. Non-pub rows never store coordinates and keep
    ``cache_key`` null.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="drinks",
        help_text="The user who logged this drink.",
        verbose_name="Účet",
    )
    client_id = models.UUIDField(
        help_text="Client-generated UUID; idempotency key for offline retries.",
        verbose_name="ID z appky (technické)",
    )
    evening_client_id = models.UUIDField(
        null=True,
        blank=True,
        help_text=(
            "Optional client-generated evening UUID (PubVisit.client_id). "
            "Released clients omit it.",
        ),
        verbose_name="ID večera z appky (technické)",
    )
    cache_key = models.CharField(
        max_length=12,
        null=True,
        db_index=True,
        help_text="Geohash-8 of pub (lat, lng), or null outside a pub.",
        verbose_name="Klíč místa (technické)",
    )
    # TextField (not bounded CharField): free text from the client. SQLite (dev /
    # tests) silently truncates an over-length CharField while Postgres (prod)
    # raises DataError, so use unbounded TextField and let the serializer enforce
    # the length bound. Same rationale for city / external_id / beer_name below.
    name = models.TextField(
        blank=True,
        default="",
        help_text="Pub name as the client saw it, or empty outside a pub.",
        verbose_name="Hospoda",
    )
    lat = models.FloatField(null=True, verbose_name="Zeměpisná šířka")
    lng = models.FloatField(null=True, verbose_name="Zeměpisná délka")
    city = models.TextField(blank=True, default="", help_text="Optional city hint from the client.", verbose_name="Město")
    external_id = models.TextField(
        blank=True,
        default="",
        help_text="Client-side provider id, e.g. Mapy.cz item id.",
        verbose_name="ID u poskytovatele mapy (technické)",
    )

    class DrinkType(models.TextChoices):
        BEER = "beer", "Pivo"
        SOFT_DRINK = "soft_drink", "Nealko"
        SHOT = "shot", "Panák"
        WINE = "wine", "Víno"

    class PlaceContext(models.TextChoices):
        PUB = "pub", "Hospoda"
        PRIVATE = "private", "Soukromě"
        OUTDOORS = "outdoors", "Venku"
        OTHER = "other", "Jinde"

    class ServingType(models.TextChoices):
        UNKNOWN = "unknown", "Neznámé"
        DRAFT = "draft", "Čepované"
        BOTTLE = "bottle", "Láhev"
        CAN = "can", "Plechovka"
        PLASTIC_BOTTLE = "plastic_bottle", "PET láhev"
        OTHER = "other", "Jiné"

    place_context = models.CharField(
        max_length=16,
        choices=PlaceContext.choices,
        default=PlaceContext.PUB,
        db_index=True,
        help_text="Where the drink was consumed. Defaults to pub for released clients.",
        verbose_name="Kde",
    )
    serving_type = models.CharField(
        max_length=16,
        choices=ServingType.choices,
        default=ServingType.UNKNOWN,
        help_text="How the drink was served; unknown when the client did not provide it.",
        verbose_name="Podání",
    )

    drink_type = models.CharField(
        max_length=16,
        choices=DrinkType.choices,
        default=DrinkType.BEER,
        db_index=True,
        help_text="Drink category. Defaults to beer for released clients and existing rows.",
        verbose_name="Druh pití",
    )

    # ``beer_name`` stays as the physical column and API export key for backward
    # compatibility. For non-beer rows it stores the generic drink name; callers
    # must use ``drink_type`` before treating it as a beer/catalog value.
    beer_name = models.TextField(help_text="Beer name (1..80 chars, enforced by the serializer).", verbose_name="Pivo")
    beer_brand = models.ForeignKey(
        BeerBrand,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="drinks",
        help_text="Matched canonical brand, if the submitted beer name was recognized.",
        verbose_name="Pivovar",
    )
    beer_brand_key = models.SlugField(
        max_length=80,
        blank=True,
        default="",
        db_index=True,
        help_text="Denormalized BeerBrand.key for future stats/filter queries.",
        verbose_name="Klíč pivovaru (technické)",
    )
    beer_brand_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Denormalized BeerBrand.name as it was at log time.",
        verbose_name="Název pivovaru",
    )
    beer_product = models.ForeignKey(
        BeerProduct,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="drinks",
        help_text="Matched canonical product, if the submitted beer name was recognized.",
        verbose_name="Pivo z katalogu",
    )
    beer_product_key = models.SlugField(
        max_length=100,
        blank=True,
        default="",
        db_index=True,
        help_text="Denormalized BeerProduct.key for future stats/filter queries.",
        verbose_name="Klíč piva (technické)",
    )
    beer_product_name = models.CharField(
        max_length=160,
        blank=True,
        default="",
        help_text="Denormalized BeerProduct.name as it was at log time.",
        verbose_name="Název piva z katalogu",
    )
    price_czk = models.PositiveSmallIntegerField(
        null=True,
        help_text="Price paid in CZK (1..1000), or null when unknown outside a pub.",
        verbose_name="Cena (Kč)",
    )
    volume_ml = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Glass volume in ml (one of 300/330/400/500/1000) or null if unknown.",
        verbose_name="Objem (ml)",
    )
    is_suspect = models.BooleanField(
        default=False,
        help_text="Whether this row is excluded from public aggregates by abuse controls.",
        verbose_name="Podezřelé",
    )
    suspect_reason = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text="Abuse flag reason: daily_cap, burst, backdated, or manual.",
        verbose_name="Důvod podezření",
    )

    # A beer is written ONCE, here, and an evening is a lens over these rows —
    # never a second table that counts. The previous shared-evening feature made
    # people log every beer twice (diary + party) and was deleted for it.
    #
    # SET_NULL, not CASCADE: deleting an evening must never delete somebody's
    # diary. Nullable, because most drinks are not part of a shared table.
    party_evening = models.ForeignKey(
        "PartyEvening",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="logged_drinks",
        help_text="The shared evening this drink was logged during, if any.",
        verbose_name="Společný večer",
    )
    xp_awarded = models.PositiveIntegerField(
        default=0,
        help_text="Pivař XP this drink earned when it was logged; summed for a night's receipt.",
        verbose_name="Získané XP",
    )

    # ---------- timestamps ----------
    drank_at = models.DateTimeField(
        help_text="When the beer was drunk (client-supplied ISO8601, or server now() if omitted).",
        verbose_name="Vypito",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")

    class Meta:
        verbose_name = "vypité pivo"
        verbose_name_plural = "vypitá piva"
        ordering = ["-drank_at"]
        indexes = [
            models.Index(fields=["account", "drank_at"]),
            models.Index(
                fields=["account", "cache_key"],
                name="pubs_drink_account_pub_idx",
            ),
            models.Index(
                fields=["account", "beer_brand"],
                name="pubs_drink_account_brand_idx",
            ),
            models.Index(
                fields=["account", "place_context"],
                name="pubs_drink_account_context_idx",
            ),
            models.Index(
                fields=["account", "evening_client_id", "drank_at"],
                name="pubs_drink_evening_idx",
            ),
            # The evening's timeline is exactly this query.
            models.Index(
                fields=["party_evening", "drank_at"],
                name="pubs_drink_party_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_drink_per_account_client_id",
            )
        ]

    def __str__(self) -> str:
        return f"{self.beer_name}, {account_label(self)}, {czech_day(self.drank_at)}"


PUB_RATING_TAGS = (
    "well_poured",
    "fast_service",
    "seating",
    "noisy",
    "slow_service",
    "overpriced",
    "regulars",
    "never_again",
)
PUB_RATING_MAX_TAGS = 3


class PubRating(models.Model):
    """
    A per-user private rating of one pub, keyed by its geohash-8 cell.

    The mobile app lets a user privately rate a pub they visited: a thumbs
    up/down ``verdict``, an optional one-word ``tag`` and a free-text ``note``.
    The row is keyed by (account, geohash-8 ``cache_key``) so the same physical
    pub collapses to one rating per account regardless of which provider id the
    client saw it under.

    Sync is two-way and conflict-resolved by LAST-WRITE-WINS on
    ``client_updated_at`` (the client's local updatedAt, NOT the server's
    ``updated_at``): a PUT whose ``updated_at`` is older than the stored
    ``client_updated_at`` is ignored, so a stale offline write never clobbers a
    newer one. An empty rating (no verdict, tag, or note) deletes the row.

    ``stars`` (1-5) and ``tags`` feed the anonymous pub ranking (``PubRanking``),
    where each account counts once. The thumbs ``verdict``, ``tag`` and ``note``
    stay private: the app promised that, so they are never aggregated.
    """

    class Verdict(models.TextChoices):
        LIKE = "like", "Palec nahoru"
        DISLIKE = "dislike", "Palec dolů"

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="pub_ratings",
        help_text="The user who owns this private rating.",
        verbose_name="Účet",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — ~38 m precision; matches PubHours.cache_key.",
        verbose_name="Klíč místa (technické)",
    )
    # TextField (not bounded CharField): free text the client controls. SQLite
    # (dev / tests) silently truncates an over-length CharField while Postgres
    # (prod) raises DataError, so use unbounded TextField and let the serializer
    # enforce the wire bound. Same rationale for external_id / tag / note below.
    name = models.TextField(
        blank=True,
        default="",
        help_text="Pub name as the client saw it (legacy ratings may have none).",
        verbose_name="Hospoda",
    )
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    external_id = models.TextField(
        blank=True,
        default="",
        help_text="Client-side provider id, e.g. Mapy.cz item id.",
        verbose_name="ID u poskytovatele mapy (technické)",
    )
    verdict = models.CharField(
        max_length=10,
        choices=Verdict.choices,
        blank=True,
        default="",
        help_text='Thumbs verdict: "like" / "dislike" / "" (none).',
        verbose_name="Verdikt",
    )
    tag = models.TextField(
        blank=True,
        default="",
        help_text="Optional one-word tag (<=64 chars, enforced by the serializer).",
        verbose_name="Štítek",
    )
    note = models.TextField(
        blank=True,
        default="",
        help_text="Optional free-text note (<=280 chars, enforced by the serializer).",
        verbose_name="Poznámka",
    )
    stars = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="1-5 stars for the anonymous pub ranking; null when not given.",
        verbose_name="Hvězdy",
    )
    tags = models.JSONField(
        default=list,
        blank=True,
        help_text="Up to 3 keys from PUB_RATING_TAGS.",
        verbose_name="Štítky",
    )
    client_updated_at = models.DateTimeField(
        help_text="Client's local updatedAt; the last-write-wins conflict key.",
        verbose_name="Upraveno v appce",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "hodnocení"
        verbose_name_plural = "hodnocení"
        ordering = ["-client_updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "cache_key"],
                name="unique_rating_per_account_pub",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name or 'Hospoda bez názvu'}, {account_label(self)}"


class PubRatingTombstone(models.Model):
    """
    Durable LWW marker for a removed private rating.

    The PubRating row is hard-deleted on removal, but the removal time must
    survive. Otherwise another device that still has the rating pushes an older
    copy on its next restore, finds no row and brings the rating back.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="pub_rating_tombstones",
    )
    cache_key = models.CharField(max_length=12)
    client_updated_at = models.DateTimeField(
        help_text="Client time of the latest removal; the last-write-wins conflict key.",
    )

    class Meta:
        verbose_name = "Pub Rating Tombstone"
        verbose_name_plural = "Pub Rating Tombstones"
        ordering = ["-client_updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "cache_key"],
                name="unique_rating_tombstone_per_account_pub",
            )
        ]

    def __str__(self) -> str:
        return f"PubRatingTombstone({self.cache_key})"


class PubFavorite(models.Model):
    """
    A pub the user saved as a favourite ("srdcovka"), keyed by its geohash-8 cell.

    Mirrors PubRating: private per account, one row per (account, ``cache_key``),
    synced two-way with LAST-WRITE-WINS on ``client_updated_at``. Removing a
    favourite deletes the row and records a PubFavoriteTombstone. Never
    aggregated and never shown to other users.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="pub_favorites",
        help_text="The user who owns this private favourite.",
        verbose_name="Účet",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — ~38 m precision; matches PubRating.cache_key.",
        verbose_name="Klíč místa (technické)",
    )
    # TextField (not bounded CharField): see PubRating rationale.
    name = models.TextField(
        blank=True,
        default="",
        help_text="Pub name as the client saw it.",
        verbose_name="Hospoda",
    )
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    external_id = models.TextField(
        blank=True,
        default="",
        help_text="Client-side provider id, e.g. Mapy.cz item id.",
        verbose_name="ID u poskytovatele mapy (technické)",
    )
    client_updated_at = models.DateTimeField(
        help_text="Client's local updatedAt; the last-write-wins conflict key.",
        verbose_name="Upraveno v appce",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "oblíbená hospoda"
        verbose_name_plural = "oblíbené hospody"
        ordering = ["-client_updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "cache_key"],
                name="unique_favorite_per_account_pub",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name or 'Hospoda bez názvu'}, {account_label(self)}"


class PubFavoriteTombstone(models.Model):
    """
    Durable LWW marker for a removed favourite, like PubRatingTombstone.

    Without it another device that still has the heart pushes an older save on
    its next restore, finds no row and brings the favourite back.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="pub_favorite_tombstones",
    )
    cache_key = models.CharField(max_length=12)
    client_updated_at = models.DateTimeField(
        help_text="Client time of the latest removal; the last-write-wins conflict key.",
    )

    class Meta:
        verbose_name = "Pub Favorite Tombstone"
        verbose_name_plural = "Pub Favorite Tombstones"
        ordering = ["-client_updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "cache_key"],
                name="unique_favorite_tombstone_per_account_pub",
            )
        ]

    def __str__(self) -> str:
        return f"PubFavoriteTombstone({self.cache_key})"


class PubVisitedMark(models.Model):
    """
    A pub the user ticked off as visited, without a date or a drink.

    Synced exactly like PubFavorite. It is not a PubVisit: an undated tick must
    never reach the diary, statistics, XP or leaderboards.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="pub_visited_marks",
        help_text="The user who ticked the pub off.",
        verbose_name="Účet",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — ~38 m precision; matches PubFavorite.cache_key.",
        verbose_name="Klíč místa (technické)",
    )
    name = models.TextField(
        blank=True,
        default="",
        help_text="Pub name as the client saw it.",
        verbose_name="Hospoda",
    )
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.TextField(
        blank=True,
        default="",
        help_text="City from the client; the app groups visited pubs by it.",
        verbose_name="Město",
    )
    external_id = models.TextField(
        blank=True,
        default="",
        help_text="Client-side provider id, e.g. Mapy.cz item id.",
        verbose_name="ID u poskytovatele mapy (technické)",
    )
    client_updated_at = models.DateTimeField(
        help_text="Client's local updatedAt; the last-write-wins conflict key.",
        verbose_name="Upraveno v appce",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "odškrtnutá hospoda"
        verbose_name_plural = "odškrtnuté hospody"
        ordering = ["-client_updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "cache_key"],
                name="unique_visited_mark_per_account_pub",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name or 'Hospoda bez názvu'}, {account_label(self)}"


class PubVisitedMarkTombstone(models.Model):
    """Durable LWW marker for a removed visited tick, like PubFavoriteTombstone."""

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="pub_visited_mark_tombstones",
    )
    cache_key = models.CharField(max_length=12)
    client_updated_at = models.DateTimeField(
        help_text="Client time of the latest removal; the last-write-wins conflict key.",
    )

    class Meta:
        verbose_name = "Pub Visited Mark Tombstone"
        verbose_name_plural = "Pub Visited Mark Tombstones"
        ordering = ["-client_updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "cache_key"],
                name="unique_visited_tombstone_per_account_pub",
            )
        ]

    def __str__(self) -> str:
        return f"PubVisitedMarkTombstone({self.cache_key})"


class PubVisit(DiaryRow):
    """
    An explicit user visit to a pub — one "evening" out.

    Whereas DrinkLog only exists when a beer was counted, this records that the
    user was at a pub at all, so a dry visit (a soda, a coffee, just meeting
    friends) still counts. Identity of one evening is (account, ``client_id``):
    the client generates a UUID per visit and re-POSTs it verbatim on offline
    retries / when it later fills in ``ended_at`` or ``closed_at``, so the unique
    constraint lets the endpoint update_or_create the same row instead of duplicating it.
    ``started_at`` is when the evening began; ``cache_key`` is the geohash-8 cell
    computed server-side.

    Future achievements (e.g. "visited 100 pubs", streaks) will be built on
    these rows.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="pub_visits",
        help_text="The user who made this visit.",
        verbose_name="Účet",
    )
    party_evening = models.ForeignKey(
        PartyEvening,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="party_visits",
        help_text="The shared evening this visit was part of, if any.",
        verbose_name="Společný večer",
    )
    client_id = models.UUIDField(
        help_text="Client-generated UUID; idempotency key for offline retries / updates.",
        verbose_name="ID z appky (technické)",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — ~38 m precision; matches PubHours.cache_key.",
        verbose_name="Klíč místa (technické)",
    )
    # TextField (not bounded CharField): see PubRating / DrinkLog rationale.
    name = models.TextField(help_text="Pub name as the client saw it.", verbose_name="Hospoda")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    city = models.TextField(blank=True, default="", help_text="Optional city hint from the client.", verbose_name="Město")
    external_id = models.TextField(
        blank=True,
        default="",
        help_text="Client-side provider id, e.g. Mapy.cz item id.",
        verbose_name="ID u poskytovatele mapy (technické)",
    )
    started_at = models.DateTimeField(
        help_text="When the evening began — the identity of the visit.",
        verbose_name="Začátek",
    )
    ended_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the evening ended (None = still open / unknown).",
        verbose_name="Konec",
    )
    closed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Explicit client-side session closure; None preserves legacy recency inference.",
        verbose_name="Uzavřeno",
    )
    client_updated_at = models.DateTimeField(
        help_text="Client's local updatedAt; the last-write-wins conflict key.",
        verbose_name="Upraveno v appce",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")

    class Meta:
        verbose_name = "návštěva"
        verbose_name_plural = "návštěvy"
        ordering = ["-started_at"]
        indexes = [
            models.Index(fields=["account", "started_at"]),
            models.Index(fields=["account", "ended_at"]),
            models.Index(
                fields=["account", "cache_key"],
                name="pubs_visit_account_pub_idx",
            ),
            models.Index(
                fields=["party_evening", "started_at"],
                name="pubs_visit_party_time_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id"],
                name="unique_visit_per_account_client_id",
            )
        ]

    def __str__(self) -> str:
        return f"{self.name}, {account_label(self)}, {czech_day(self.started_at)}"


class PubVisitReaction(models.Model):
    """A friend's "Na zdraví" to somebody sitting in a pub right now.

    Parta's "Teď venku" rows come from visits, not broadcasts, so this is the
    reaction for a friend who never broadcast. Identity is (visit, account): a
    re-tap upserts the same row. Both FKs CASCADE, so the row goes with the visit
    or the account, like ``FriendActivityReaction``.
    """

    class Kind(models.TextChoices):
        CHEERS = "cheers", "Cheers"

    visit = models.ForeignKey(PubVisit, on_delete=models.CASCADE, related_name="reactions")
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="visit_reactions")
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.CHEERS)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["visit", "account"], name="unique_visit_reaction_per_account")
        ]

    def __str__(self) -> str:
        return f"PubVisitReaction({self.account_id} -> {self.visit_id}: {self.kind})"


class OfflineMutationTombstone(models.Model):
    """
    Remove-wins marker for at-least-once mobile and wearable mutations.

    A delayed POST may arrive after the user already undid a drink or deleted a
    visit. Keeping only the account-scoped resource + client UUID prevents that
    stale replay from resurrecting private data without retaining its payload.
    """

    class Resource(models.TextChoices):
        DRINK = "drink", "Drink"
        PUB_VISIT = "pub_visit", "Pub visit"

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="offline_mutation_tombstones",
    )
    resource = models.CharField(max_length=16, choices=Resource.choices)
    client_id = models.UUIDField()
    deleted_at = models.DateTimeField(auto_now_add=True)
    client_updated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Last removed visit revision; null for immutable drink deletions.",
    )

    class Meta:
        verbose_name = "Offline mutation tombstone"
        verbose_name_plural = "Offline mutation tombstones"
        constraints = [
            models.UniqueConstraint(
                fields=["account", "resource", "client_id"],
                name="unique_offline_tombstone",
            )
        ]

    def __str__(self) -> str:
        return f"OfflineMutationTombstone({self.resource})"


class PubSearchCache(models.Model):
    """
    Legacy nearby-search seed rows retained for local-only discovery.

    These rows were originally populated from Mapy.com. GET /v1/pubs/near may
    still read them as immutable fallback data, but never refreshes them through
    the provider API. New Mapy.com calls are reserved for adding a missing pub.

    Identity is (cache_key, radius_bucket):
      * cache_key is a geohash at precision 6 (~1.2 km × 0.6 km cell). The
        original search ran from the user's actual request coordinate.
      * radius_bucket is the smallest of [5, 15, 50, 100] km that covers the
        requested radius, so a 25 km and a 40 km request in the same cell share
        the 50 km row.
    """

    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-6 of the request coordinate — ~1.2 km × 0.6 km cell.",
        verbose_name="Klíč oblasti (technické)",
    )
    radius_bucket = models.PositiveIntegerField(
        help_text="Smallest covering radius bucket in km (one of 5, 15, 50, 100).",
        verbose_name="Okruh (km)",
    )
    items = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Trimmed Mapy.cz suggest items: "
            '[{"name", "label", "position": {"lat", "lon"}, '
            '"regionalStructure": [{"name", "type"}, ...]}].',
        ),
        verbose_name="Výsledky",
    )
    fetched_at = models.DateTimeField(
        help_text="When the upstream Mapy.cz fetch that produced these items completed.",
        verbose_name="Staženo",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "cache hledání"
        verbose_name_plural = "cache hledání"
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "radius_bucket"],
                name="unique_pub_search_cache_cell_radius",
            )
        ]

    def __str__(self) -> str:
        return f"Hledání v okruhu {self.radius_bucket} km, {czech_day(self.updated_at)}"


class PubContributionLog(models.Model):
    """
    Append-only history of community contributions, for audit and revert.

    One row per (account, client_id, kind): the client generates a UUID per
    submission and re-POSTs it verbatim on offline retries, so the unique
    constraint lets the endpoint get_or_create the same row instead of
    duplicating it. ``payload`` stores exactly what was submitted for that kind:
    the hours_json dict, the legacy beers list, or a beers/menu-type dict from
    clients that support rotating tap offers.
    """

    class Kind(models.TextChoices):
        HOURS = "hours", "Otevírací doba"
        BEERS = "beers", "Piva na čepu"

    account = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contribution_logs",
        verbose_name="Účet",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of the contributed pub coordinates.",
        verbose_name="Klíč místa (technické)",
    )
    name = models.CharField(max_length=255, verbose_name="Hospoda")
    lat = models.FloatField(verbose_name="Zeměpisná šířka")
    lng = models.FloatField(verbose_name="Zeměpisná délka")
    kind = models.CharField(max_length=16, choices=Kind.choices, db_index=True, verbose_name="Druh")
    payload = models.JSONField(
        help_text="The submitted data for this kind (hours_json dict or beers list).",
        verbose_name="Data",
    )
    client_id = models.UUIDField(
        help_text="Client-generated UUID; idempotency key for offline retries.",
        verbose_name="ID z appky (technické)",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Vytvořeno")

    class Meta:
        verbose_name = "příspěvek"
        verbose_name_plural = "příspěvky"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "client_id", "kind"],
                name="unique_contribution_per_account_client_id_kind",
            )
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()}: {self.name}"


class AmenityKind(models.Model):
    """
    Canonical catalogue of mappable pub amenities ("Zmapuj hospodu").

    Server-driven so the set can grow without a mobile release. The client GETs
    this list (GET /v1/pub-amenities/kinds) to render the mapping sheet. Voting
    against an unknown/inactive key on the WRITE path is IGNORED (not 400) for
    additive forward-compat; the future map FILTER param is the only place an
    unknown key is a 400 (a client bug). Mirrors BeerBrand: stable slug + rank.
    """

    class Group(models.TextChoices):
        PAYMENT = "payment", gettext_lazy("Platba")
        SEATING = "seating", gettext_lazy("Posezení")
        GAMES = "games", gettext_lazy("Zábava")
        ATMOSPHERE = "atmosphere", gettext_lazy("Atmosféra")
        PRACTICAL = "practical", gettext_lazy("Praktické")

    key = models.SlugField(
        max_length=40,
        unique=True,
        db_index=True,
        help_text="Stable ASCII id, e.g. payment_card, seating_garden, game_darts. NEVER renamed/reused.",
    )
    label = models.CharField(max_length=80, help_text="Czech display label, e.g. 'Platba kartou'.")
    short_label = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Optional compact chip label.",
    )
    label_en = models.CharField(
        max_length=80,
        blank=True,
        default="",
        help_text="English display label, e.g. 'Card payment'. Falls back to label when blank.",
    )
    short_label_en = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Optional compact English chip label.",
    )
    icon = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="IconGlyph export name the client renders, e.g. 'CreditCardIcon'. NO emoji.",
    )
    group = models.CharField(max_length=16, choices=Group.choices, db_index=True)
    rank = models.PositiveSmallIntegerField(
        default=1000,
        db_index=True,
        help_text="Lower ranks render earlier.",
    )
    filter_candidate = models.BooleanField(
        default=True,
        help_text="Whether this is a planned map-filter facet (design signal; filter is future).",
    )
    active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Amenity Kind"
        verbose_name_plural = "Amenity Kinds"
        ordering = ["rank", "key"]

    def __str__(self) -> str:
        return f"AmenityKind({self.key} — {self.label})"


class PubAmenityVote(models.Model):
    """
    One user's yes/no vote that a pub has a given amenity, keyed by geohash-8.

    PUBLIC community input (NOT private, unlike PubRating): every vote feeds the
    confidence-weighted PubAmenity aggregate everyone sees and the future map
    filter. Identity is (account, cache_key, amenity_key) so the same physical
    pub + amenity collapses to ONE current vote per account regardless of which
    provider id the client saw — a flip yes->no OVERWRITES, it does not stack.

    Two-way sync, LAST-WRITE-WINS on the client's ``client_updated_at`` (NOT the
    server's updated_at), per AMENITY (not per report) — see §5.2. A wire vote
    value of null is an explicit RETRACTION (tombstone): it deletes the user's
    row, guarded by the same LWW timestamp. Absent-from-payload means 'no change'
    (the client sends one amenity per request — §4.2).
    """

    class Value(models.TextChoices):
        YES = "yes", "Has it"
        NO = "no", "Doesn't have it"

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="amenity_votes",
        help_text="The user who cast this vote.",
    )
    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — matches PubHours / PubRating.cache_key.",
    )
    pub_identity_key = models.CharField(
        max_length=320,
        db_index=True,
        default="",
        help_text="cache_key plus normalized pub name; separates businesses sharing one geohash cell.",
    )
    amenity_key = models.SlugField(
        max_length=40,
        db_index=True,
        help_text="AmenityKind.key this vote is about.",
    )
    # Free text the client controls → TextField, NEVER bounded CharField (SQLite
    # truncates silently, Postgres raises DataError). Bound enforced in the
    # serializer. name is also the geohash-8 collision guard (§2.6).
    name = models.TextField(blank=True, default="", help_text="Pub name as the client saw it.")
    lat = models.FloatField(
        help_text="Server-side only: derives cache_key; never exposed in reads."
    )
    lng = models.FloatField(
        help_text="Server-side only: derives cache_key; never exposed in reads."
    )
    city = models.TextField(blank=True, default="")
    external_id = models.TextField(
        blank=True, default="", help_text="Client provider id (Mapy item id)."
    )
    value = models.CharField(
        max_length=3,
        choices=Value.choices,
        help_text='"yes" | "no". A retraction deletes the row instead of storing empty.',
    )
    awarded_xp = models.PositiveIntegerField(
        default=0,
        help_text="XP this row has EVER paid out. Gates idempotent XP — a flip/re-vote pays 0 (§7.3).",
    )
    client_updated_at = models.DateTimeField(
        help_text="Client's local updatedAt; the last-write-wins conflict key (per amenity).",
    )
    taxonomy_version = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Which bundled taxonomy version the client captured this vote under "
            "(mobile CURRENT_TAXONOMY_VERSION). Optional, analytics-only — NEVER a "
            "validation gate. Lets us spot votes cast under an old amenity set and "
            "drive future re-check nudges. Absent (legacy/unknown clients) is fine."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pub Amenity Vote"
        verbose_name_plural = "Pub Amenity Votes"
        ordering = ["-client_updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "pub_identity_key", "amenity_key"],
                name="unique_amenity_vote_per_account_pub",
            )
        ]
        indexes = [
            # GET /v1/pub-amenities/votes lists by account; restore on reinstall.
            models.Index(fields=["account", "cache_key"]),
            # Aggregate recount slice: all votes for one pub identity + amenity.
            models.Index(fields=["pub_identity_key", "amenity_key"]),
        ]

    def __str__(self) -> str:
        return f"PubAmenityVote({self.amenity_key}={self.value} [{self.cache_key}])"


class PubAmenityVoteTombstone(models.Model):
    """
    Durable LWW marker for a retracted amenity vote.

    The live PubAmenityVote row is hard-deleted on retraction so it no longer
    contributes to public aggregates, but the deletion timestamp must survive.
    Otherwise an older offline yes/no retry can arrive later, find no live row,
    and resurrect a vote that the user already cleared.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="amenity_vote_tombstones",
    )
    cache_key = models.CharField(max_length=12, db_index=True)
    pub_identity_key = models.CharField(max_length=320, db_index=True, default="")
    amenity_key = models.SlugField(max_length=40)
    name = models.TextField(blank=True, default="")
    client_updated_at = models.DateTimeField(
        help_text="Client timestamp of the latest retraction for LWW conflict checks.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pub Amenity Vote Tombstone"
        verbose_name_plural = "Pub Amenity Vote Tombstones"
        ordering = ["-client_updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "pub_identity_key", "amenity_key"],
                name="unique_amenity_vote_tombstone",
            )
        ]
        indexes = [
            models.Index(fields=["account", "cache_key"]),
        ]

    def __str__(self) -> str:
        return f"PubAmenityVoteTombstone({self.amenity_key} [{self.cache_key}])"


class PubAmenity(models.Model):
    """
    Confidence-weighted community truth for one (pub, amenity), aggregated from
    PubAmenityVote. One row per (cache_key, amenity_key). PUBLIC (no account FK on
    the row identity). This is the everyone-sees-it fact AND the queryable path
    for the map filter ("pubs with garden + wifi"), exactly as PubBeerBrand
    is for "pubs serving brand X".

    Recomputed synchronously on every vote write (no Celery). The recompute holds
    a row lock on THIS aggregate row (get_or_create then select_for_update) so
    concurrent voters on a hot pub serialize and counts never lost-update (§5.3).
    """

    class Status(models.TextChoices):
        YES = "yes", "Has it"
        NO = "no", "Doesn't have it"
        DISPUTED = "disputed", "Disputed"
        UNKNOWN = "unknown", "Not enough votes"

    cache_key = models.CharField(
        max_length=12,
        db_index=True,
        help_text="Geohash-8 of (lat, lng) — matches PubAmenityVote / PubHours.",
    )
    pub_identity_key = models.CharField(
        max_length=320,
        db_index=True,
        default="",
        help_text="cache_key plus normalized pub name; aggregate identity for one business.",
    )
    amenity_key = models.SlugField(max_length=40, db_index=True)

    # Last-known pub identity (denormalised from the most recent vote, same as
    # PubBeerBrand stores name/lat/lng/city). Free text → TextField. name is the
    # collision guard surfaced in reads (§2.6); lat/lng feed the bbox scan
    # and are NOT exposed in the read payload (§6 privacy).
    name = models.TextField(blank=True, default="")
    lat = models.FloatField()
    lng = models.FloatField()
    city = models.TextField(blank=True, default="")
    external_id = models.TextField(blank=True, default="")

    yes_count = models.PositiveIntegerField(default=0)
    no_count = models.PositiveIntegerField(default=0)
    distinct_voter_count = models.PositiveIntegerField(
        default=0,
        help_text="Distinct accounts that have a live vote here (one per account by unique constraint).",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.UNKNOWN,
        db_index=True,
    )
    confidence = models.FloatField(
        default=0.0,
        help_text="0.0–1.0 agreement×volume score; stored (indexable), recomputed on write. See §5.4.",
    )
    first_mapper = models.ForeignKey(
        Account,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="amenities_first_mapped",
        help_text="Account that created this aggregate row (the FIRST vote). IMMUTABLE — never reattributed.",
    )
    first_mapped_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Server time the first vote created this row. Immutable.",
    )
    last_updated = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        help_text="Server time of the last vote that touched this aggregate.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Pub Amenity"
        verbose_name_plural = "Pub Amenities"
        ordering = ["-last_updated"]
        constraints = [
            models.UniqueConstraint(
                fields=["pub_identity_key", "amenity_key"],
                name="unique_pub_amenity",
            )
        ]
        indexes = [
            # Map filter: "which pubs have amenity X with status yes".
            models.Index(fields=["amenity_key", "status"]),
            # Read all amenities for one pub cell (dedicated GET, §4.4).
            models.Index(fields=["cache_key"]),
            # Recompute/read the exact business inside a geohash collision cell.
            models.Index(fields=["pub_identity_key", "amenity_key"]),
        ]

    def __str__(self) -> str:
        return f"PubAmenity({self.amenity_key} [{self.cache_key}] — {self.status})"


class AmenityXpLedger(models.Model):
    """
    Durable "base Mapér XP already paid" marker for one (account, cache_key,
    amenity_key) — survives a vote-row delete (§7.3).

    The PubAmenityVote.awarded_xp gate cannot survive a retraction (which HARD-
    deletes the row), so a retract-then-revote would re-pay base XP and re-count
    the distinct pub. This ledger row is written the first time base XP is paid
    for a (account, pub, amenity) and is NEVER deleted, so re-voting the same
    fact after a retraction pays 0 (the only way to earn XP is to map facts you
    have never mapped). It also backs the distinct-mapped-pub counter: a pub is
    "new for the account" only when no ledger row exists yet for its cache_key.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="amenity_xp_ledger",
    )
    cache_key = models.CharField(max_length=12, db_index=True)
    pub_identity_key = models.CharField(max_length=320, db_index=True, default="")
    amenity_key = models.SlugField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Amenity XP Ledger"
        verbose_name_plural = "Amenity XP Ledger"
        constraints = [
            models.UniqueConstraint(
                fields=["account", "pub_identity_key", "amenity_key"],
                name="unique_amenity_xp_ledger",
            )
        ]
        indexes = [
            # Distinct-mapped-pub check: any ledger row for (account, pub identity).
            models.Index(fields=["account", "pub_identity_key"]),
        ]

    def __str__(self) -> str:
        return f"AmenityXpLedger({self.amenity_key} [{self.cache_key}])"


class AccountMappedPub(models.Model):
    """
    Durable "this account has ever mapped this pub" marker.

    `mapped_pubs_count` is incremented from this unique row, not from a pre-check
    over AmenityXpLedger, so two concurrent first votes on different amenities at
    the same pub cannot double-count the pub.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="mapped_pubs",
    )
    cache_key = models.CharField(max_length=12, db_index=True)
    pub_identity_key = models.CharField(max_length=320, db_index=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Account Mapped Pub"
        verbose_name_plural = "Account Mapped Pubs"
        constraints = [
            models.UniqueConstraint(
                fields=["account", "pub_identity_key"],
                name="unique_account_mapped_pub",
            )
        ]

    def __str__(self) -> str:
        return f"AccountMappedPub([{self.cache_key}])"


class AccountPubCompletion(models.Model):
    """
    Durable "this account's votes brought this pub to 100%" marker, one row per
    (account, cache_key) — pays the pub-complete bonus AT MOST ONCE per
    (account, pub), ever (§7.3).

    Gating the bonus on the live _pub_is_complete() check alone let a
    retract-then-revote re-pay the +pub_complete_bonus and re-bump
    completed_pubs_count while the pub stayed complete via other voters. This
    marker is created the first time the account completes the pub and is never
    deleted, so completion never re-pays.
    """

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="pub_completions",
    )
    cache_key = models.CharField(max_length=12, db_index=True)
    pub_identity_key = models.CharField(max_length=320, db_index=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Account Pub Completion"
        verbose_name_plural = "Account Pub Completions"
        constraints = [
            models.UniqueConstraint(
                fields=["account", "pub_identity_key"],
                name="unique_account_pub_completion",
            )
        ]

    def __str__(self) -> str:
        return f"AccountPubCompletion([{self.cache_key}])"


class PubCommunityXpLedger(models.Model):
    """
    Durable "first-fact Mapér XP already paid for this pub's hours/beers" marker,
    one row per (account, cache_key, kind).

    Opening hours and beers are last-writer-wins community data (no vote
    aggregate), so unlike amenities there is no retract/flip to guard against —
    but the contribution queue retries the same POST for durability and the user
    can re-edit a pub any time. This ledger pays the per-fact XP AT MOST ONCE per
    (account, cache_key, kind): the first time an account contributes hours (or
    beers) to a pub earns XP; every later edit or retried POST pays 0. Mirrors
    AmenityXpLedger and is NEVER deleted.
    """

    class Kind(models.TextChoices):
        HOURS = "hours", "Opening hours"
        BEERS = "beers", "Beers on tap"

    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="community_xp_ledger",
    )
    cache_key = models.CharField(max_length=12, db_index=True)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Pub Community XP Ledger"
        verbose_name_plural = "Pub Community XP Ledger"
        constraints = [
            models.UniqueConstraint(
                fields=["account", "cache_key", "kind"],
                name="unique_pub_community_xp_ledger",
            )
        ]

    def __str__(self) -> str:
        return f"PubCommunityXpLedger({self.kind} [{self.cache_key}])"


class PubGeocodingMiss(models.Model):
    """Short-lived, shared negative cache; never stores an address or GPS."""

    address_hash = models.CharField(max_length=64, primary_key=True)
    expires_at = models.DateTimeField(db_index=True)


class ExternalApiDailyUsage(models.Model):
    """Shared per-day request counter for metered external API operations."""

    provider = models.CharField(max_length=32)
    operation = models.CharField(max_length=64)
    day = models.DateField()
    request_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "operation", "day"],
                name="unique_external_api_daily_usage",
            )
        ]

    def __str__(self) -> str:
        return f"{self.provider}/{self.operation}/{self.day}: {self.request_count}"


class ApiRateLimitBucket(models.Model):
    """Shared fixed-window API throttle state.

    ``identity_hash`` is a keyed digest; raw account identifiers and IP
    addresses never enter this table.
    """

    scope = models.CharField(max_length=64)
    identity_hash = models.CharField(max_length=64)
    window_started_at = models.DateTimeField()
    request_count = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "identity_hash", "window_started_at"],
                name="unique_api_rate_limit_bucket",
            )
        ]
        indexes = [
            models.Index(fields=["window_started_at"], name="api_rate_window_idx"),
        ]


class AccountExportJob(models.Model):
    """Durable account-export delivery claimed by the background worker."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        DELIVERED = "delivered", "Delivered"
        FAILED = "failed", "Failed"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    account = models.ForeignKey(
        Account,
        on_delete=models.CASCADE,
        related_name="export_jobs",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempt_count = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    lease_expires_at = models.DateTimeField(null=True, blank=True)
    lease_token = models.UUIDField(null=True, blank=True, editable=False)
    delivered_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    last_error_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["status", "next_attempt_at"],
                name="account_export_ready_idx",
            ),
            models.Index(fields=["lease_expires_at"], name="account_export_lease_idx"),
            models.Index(fields=["status", "failed_at"], name="account_export_failed_idx"),
        ]


class PartyGame(models.Model):
    """
    One game a table put on the table, during one party evening.

    The catalogue itself never travels. `catalog_key` is all the wire carries —
    an app that does not know the key still has `name` and the scoreboard, so a
    phone one release behind can watch a game it has never heard of instead of
    rendering a blank. That is the same additive rule the rest of this API
    follows: new keys are not a breaking change.

    `scoring` is copied onto the row rather than looked up, because it decides
    whether the result may name a winner, and that answer must not change under
    an old result when the catalogue is edited later.
    """

    class Scoring(models.TextChoices):
        POINTS = "points", "Points"
        DRINKS = "drinks", "Drinks"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, db_index=True)
    client_id = models.UUIDField(help_text="Client-generated idempotency key for offline retries.")
    evening = models.ForeignKey(PartyEvening, on_delete=models.CASCADE, related_name="games")
    started_by = models.ForeignKey(
        "pubs.Account",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="started_party_games",
    )
    catalog_key = models.CharField(max_length=40)
    name = models.CharField(max_length=80)
    scoring = models.CharField(max_length=8, choices=Scoring.choices, default=Scoring.POINTS)
    # Frozen when the game is created. An account merge can move the game to a
    # canonical evening with a different join code, but must never reshuffle a
    # deck that is already on the table.
    seed = models.PositiveIntegerField(editable=False)
    # Public Account UUIDs, frozen in lobby order. An empty list means the game
    # is on the table but its lobby has not selected players yet.
    # Membership is allowed to change while a game is running; deriving this
    # list from today's active members would make two phones fold the same quiz
    # answers against different teams. UUID strings keep the snapshot stable
    # without turning game participation into another durable social relation.
    roster_account_ids = models.JSONField(default=list, blank=True)
    # Once a participant is hard-purged, opaque historical/future payloads for
    # this game stay empty. The flag contains no identity and closes the race
    # where a stale offline writer resumes after the one-time purge scrub.
    payloads_redacted = models.BooleanField(default=False)
    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["started_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["evening", "client_id"], name="unique_party_game_client"
            ),
            models.UniqueConstraint(
                fields=["evening", "catalog_key"], name="unique_party_game_catalog"
            ),
            models.UniqueConstraint(
                fields=["evening"],
                condition=Q(ended_at__isnull=True),
                name="unique_active_party_game_evening",
            ),
        ]
        indexes = [models.Index(fields=["evening", "started_at"], name="party_game_evening_idx")]

    def __str__(self) -> str:
        return f"PartyGame({self.public_id})"

    def save(self, *args, **kwargs) -> None:
        if self.seed is None:
            self.seed = party_game_seed(self.evening.join_code, self.catalog_key)
            update_fields = kwargs.get("update_fields")
            if update_fields is not None:
                kwargs["update_fields"] = [*update_fields, "seed"]
        super().save(*args, **kwargs)


class PartyGameAlias(models.Model):
    """A retired server game UUID that still resolves to its canonical game."""

    public_id = models.UUIDField(unique=True)
    game = models.ForeignKey(
        PartyGame,
        on_delete=models.CASCADE,
        related_name="aliases",
    )
    created_at = models.DateTimeField(auto_now_add=True)


class PartyGameEvent(models.Model):
    """
    Append-only. The score is the SUM of these rows, never a stored total.

    Two people at one table tap a point at the same moment; with a stored total
    the second write silently overwrites the first and a point disappears. As
    events they simply both land. It also means a phone that was offline can
    post what it recorded whenever it gets signal, in any order, without
    reconciling anything.

    `id` is the cursor. Clients ask for everything after the last id they saw,
    which is what makes catch-up after a dropped connection the same code path
    as the live stream — a reconnect is a `since`, not a special case.
    """

    class Kind(models.TextChoices):
        #: System-owned envelope emitted with the PartyGame row so a phone
        #: already following the table can discover the new game immediately.
        START = "start", "Start"
        SCORE = "score", "Score"
        FINISH = "finish", "Finish"
        #: An answer in a quiz. The detail lives in `payload`, because a score is
        #: one number and an answer is a question plus a choice — and inventing
        #: two more columns for one game is how an events table stops being one.
        ANSWER = "answer", "Answer"
        #: Opaque gameplay interaction (a prompt advance, draw, pick or dice
        #: roll).  The app owns the payload schema; the API only gives every
        #: phone one append-only order to fold.
        ACTION = "action", "Action"

    game = models.ForeignKey(PartyGame, on_delete=models.CASCADE, related_name="events")
    account = models.ForeignKey(
        "pubs.Account",
        on_delete=models.SET_NULL,
        related_name="party_game_events",
        null=True,
        blank=True,
    )
    client_id = models.UUIDField(
        help_text="Idempotency key; a retried event must not double-count."
    )
    kind = models.CharField(max_length=8, choices=Kind.choices)
    #: Whose score moved. Their own account, or another member at the table —
    #: at a pub one phone often keeps score for everybody.
    subject = models.ForeignKey(
        "pubs.Account",
        on_delete=models.SET_NULL,
        related_name="party_game_scores",
        null=True,
        blank=True,
    )
    #: Signed, so taking a point back is another event rather than a deletion.
    delta = models.SmallIntegerField(default=0)
    #: Whatever this kind of event needs beyond a delta — the question and the
    #: chosen option for an answer, nothing at all for a score. Opaque to the
    #: server: the rules that read it live in the app, and a server that parses
    #: game payloads is a server that needs deploying whenever a game changes.
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["game", "client_id"], name="unique_party_game_event_client"
            )
        ]
        indexes = [models.Index(fields=["game", "id"], name="party_game_event_cursor_idx")]

    def __str__(self) -> str:
        return f"{self.kind}:{self.delta} on {self.game_id}"


from .community_events import (  # noqa: E402,F401
    CommunityEvent,
    CommunityEventMembership,
    CommunityEventTeam,
    CommunityEventTeamMembership,
)
from .pub_events import PubEvent  # noqa: E402,F401


class TourPlan(models.Model):
    """Explicitly published itinerary. Private progress never reaches the server."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="tours")
    title = models.CharField(max_length=60)
    scheduled_date = models.DateField(null=True, blank=True)
    scheduled_time = models.TimeField(null=True, blank=True)
    timezone = models.CharField(max_length=64, default="Europe/Prague")
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return self.title


class TourStop(models.Model):
    plan = models.ForeignKey(TourPlan, on_delete=models.CASCADE, related_name="stops")
    client_id = models.UUIDField()
    position = models.PositiveSmallIntegerField()
    pub_id = models.CharField(max_length=256)
    cache_key = models.CharField(max_length=32, null=True, blank=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=500, blank=True)
    lat = models.FloatField()
    lon = models.FloatField()
    # Author-written, one line. Released apps omit the key; the owner PUT keeps it then.
    challenge = models.CharField(max_length=120, blank=True, default="", db_default="")

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["plan", "client_id"], name="tour_stop_identity"),
            models.UniqueConstraint(fields=["plan", "position"], name="tour_stop_position"),
            models.UniqueConstraint(fields=["plan", "pub_id"], name="tour_stop_pub"),
        ]


class TourShare(models.Model):
    plan = models.OneToOneField(TourPlan, on_delete=models.CASCADE, related_name="share")
    # A random operation UUID is the nonce for an HMAC under SECRET_KEY. A DB
    # leak alone cannot recover the capability; authenticated owners can recover
    # the same URL on another device. SECRET_KEY rotation revokes all old URLs.
    operation_id = models.UUIDField()
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class TourOperation(models.Model):
    result_revision = models.PositiveIntegerField(default=0)
    result_share_operation_id = models.UUIDField(null=True, blank=True)
    plan = models.ForeignKey(TourPlan, on_delete=models.CASCADE, related_name="operations")
    operation_id = models.UUIDField()
    kind = models.CharField(max_length=8)
    fingerprint = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["plan", "operation_id"], name="tour_operation_identity"),
        ]


class TourPublication(models.Model):
    """A frozen public copy of a tour, changed only by publishing it again.

    Editing the plan or its party link never reaches the public copy. The author
    stays attached through the plan owner and is shown by nickname and avatar.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "Zveřejněná"
        HIDDEN = "hidden", "Skrytá"
        UNPUBLISHED = "unpublished", "Stažená"

    plan = models.OneToOneField(TourPlan, on_delete=models.CASCADE, related_name="publication", verbose_name="Plán túry")
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, verbose_name="Veřejné ID (technické)")
    # Public links are not secrets, so a random stored token is enough.
    token = models.CharField(max_length=32, unique=True, verbose_name="Token (technické)")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE, db_index=True, verbose_name="Stav")
    hidden_reason = models.CharField(max_length=32, blank=True, default="", verbose_name="Důvod skrytí")
    revision = models.PositiveIntegerField(default=1, verbose_name="Revize (technické)")
    plan_revision = models.PositiveIntegerField(verbose_name="Revize plánu (technické)")
    snapshot = models.JSONField(verbose_name="Obsah túry")
    title = models.CharField(max_length=60, verbose_name="Název")
    city = models.CharField(max_length=128, blank=True, default="", verbose_name="Město")
    start_lat = models.FloatField(verbose_name="Start: šířka")
    start_lon = models.FloatField(verbose_name="Start: délka")
    stop_count = models.PositiveSmallIntegerField(verbose_name="Zastávky")
    walk_m = models.PositiveIntegerField(verbose_name="Chůze (m)")
    has_challenges = models.BooleanField(default=False, verbose_name="Má výzvy")
    # Title, pubs and addresses folded to plain lowercase ASCII, so "tygr" finds "U Zlatého tygra".
    search_text = models.TextField(blank=True, default="", verbose_name="Text pro hledání (technické)")
    # A cache of who walked it, refreshed from TourRunMember at most every few minutes.
    people_count = models.PositiveIntegerField(default=0, verbose_name="Lidí prošlo")
    people_count_at = models.DateTimeField(null=True, blank=True, verbose_name="Lidi spočítáni")
    # A new route or an admin reset counts walkers from here on.
    count_since = models.DateTimeField(default=timezone.now, verbose_name="Počítáno od")
    rules_accepted_at = models.DateTimeField(verbose_name="Pravidla přijata")
    published_at = models.DateTimeField(default=timezone.now, verbose_name="Zveřejněno")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="Upraveno")

    class Meta:
        verbose_name = "túra"
        verbose_name_plural = "túry"
        indexes = [models.Index(fields=["status", "start_lat", "start_lon"], name="tour_publication_geo")]

    def __str__(self) -> str:
        return self.title


class TourRun(models.Model):
    """A party walking one public tour together.

    Only membership and a "walked half the pubs" flag reach the server; which
    stops, when, beers and location stay on each phone.
    """

    id = models.UUIDField(primary_key=True, editable=False)  # the organizer's local run id
    publication = models.ForeignKey(TourPublication, on_delete=models.CASCADE, related_name="runs")
    # A deleted organizer must not take the rest of the party's walks with them.
    organizer = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL, related_name="organized_tour_runs")
    registered_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)


class TourRunMember(models.Model):
    run = models.ForeignKey(TourRun, on_delete=models.CASCADE, related_name="members")
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="tour_run_memberships")
    joined_at = models.DateTimeField(default=timezone.now)
    left_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["run", "account"], name="tour_run_member_identity")]
        indexes = [models.Index(fields=["account", "completed_at"], name="tour_run_member_done")]


class TourInvite(models.Model):
    """A Parta friend invited to someone's dated tour, with their answer.

    The invitee opens the tour through the plan's share link; the invite only
    records who was asked and whether they go. The owner is the plan's owner.
    """

    class Status(models.TextChoices):
        INVITED = "invited", "Invited"
        GOING = "going", "Going"
        DECLINED = "declined", "Declined"

    plan = models.ForeignKey(TourPlan, on_delete=models.CASCADE, related_name="invites")
    invitee = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="tour_invites")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.INVITED)
    # The share link generation the last push named. A rotated or recreated link leaves the invite re-sendable.
    share_operation_id = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["plan", "invitee"], name="tour_invite_identity")]


class TransitFeed(models.Model):
    """One imported PID GTFS timetable. Only the active feed is ever read.

    The rows below a feed are a compact copy of the timetable: stops, distinct
    stop sequences ("patterns") and one row per trip with its departure times,
    never the 1.8M raw stop_times rows. Service days are expanded only for a
    short window around the import day.
    """

    source = models.CharField(max_length=500)
    sha256 = models.CharField(max_length=64)
    # What clients see; changes whenever the stored data can change.
    version = models.CharField(max_length=40)
    etag = models.CharField(max_length=255, blank=True, default="")
    last_modified = models.CharField(max_length=64, blank=True, default="")
    # Validity declared by feed_info.txt, informational only.
    feed_start = models.DateField(null=True, blank=True)
    feed_end = models.DateField(null=True, blank=True)
    # The service days expanded into TransitServiceDate.
    window_start = models.DateField()
    window_end = models.DateField()
    imported_at = models.DateTimeField(default=timezone.now)
    checked_at = models.DateTimeField(default=timezone.now)
    active = models.BooleanField(default=False, db_index=True)


class TransitStop(models.Model):
    """A boarding platform used by at least one stored trip."""

    feed = models.ForeignKey(TransitFeed, on_delete=models.CASCADE, related_name="+")
    stop_id = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    lat = models.FloatField()
    lng = models.FloatField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["feed", "stop_id"], name="transit_stop_identity")
        ]
        indexes = [models.Index(fields=["feed", "lat", "lng"], name="transit_stop_geo")]


class TransitPatternStop(models.Model):
    """Stop ``idx`` of a distinct ordered stop sequence shared by many trips."""

    feed = models.ForeignKey(TransitFeed, on_delete=models.CASCADE, related_name="+")
    pattern = models.PositiveIntegerField()
    idx = models.PositiveSmallIntegerField()
    stop_id = models.CharField(max_length=64)
    can_board = models.BooleanField()
    can_alight = models.BooleanField()

    class Meta:
        indexes = [models.Index(fields=["feed", "stop_id"], name="transit_pattern_stop")]


class TransitTrip(models.Model):
    """One scheduled run of a pattern.

    ``departures[idx]`` is seconds after the service day's noon minus 12 h (the
    GTFS clock, can exceed 24 h), or -1 when the feed has no time for that stop.
    """

    feed = models.ForeignKey(TransitFeed, on_delete=models.CASCADE, related_name="+")
    pattern = models.PositiveIntegerField()
    route_short_name = models.CharField(max_length=32)
    route_type = models.PositiveSmallIntegerField()
    headsign = models.CharField(max_length=255, blank=True, default="")
    service_id = models.CharField(max_length=64)
    departures = models.JSONField()

    class Meta:
        indexes = [models.Index(fields=["feed", "pattern"], name="transit_trip_pattern")]


class TransitServiceDate(models.Model):
    """A day on which trips of ``service_id`` run, inside the feed's window."""

    feed = models.ForeignKey(TransitFeed, on_delete=models.CASCADE, related_name="+")
    service_id = models.CharField(max_length=64)
    date = models.DateField()

    class Meta:
        indexes = [models.Index(fields=["feed", "date"], name="transit_service_date")]


class XpEvent(models.Model):
    """One XP award, kept so the app can say what moved the account up a level.

    Written next to every Pivař and Mapér XP increment. The counters on
    AccountUsageStats stay the source of truth; this log only explains them.
    Rows older than ``pubs.xp_events.XP_EVENT_RETENTION`` are pruned when the
    owner reads them.
    """

    class Reason(models.TextChoices):
        DRINK = "drink", "Drink"
        PHOTO = "photo", "Photo"
        CHECKIN = "checkin", "Check-in"
        MAPPING = "mapping", "Mapping"
        COMMUNITY = "community", "Hours or menu"
        CONTEST = "contest", "Photo contest"

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="xp_events")
    reason = models.CharField(max_length=16, choices=Reason.choices)
    amount = models.PositiveIntegerField()
    cache_key = models.CharField(max_length=12, blank=True, default="")
    pub_name = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=["account", "-created_at"], name="xp_event_account_recent")]

    def __str__(self) -> str:
        return f"XpEvent({self.reason} +{self.amount})"


class PubReach(models.TextChoices):
    """What a pub reach counter counts and where it happened."""

    MAP_IMPRESSION = "map_impression", "Zobrazení na mapě"
    DETAIL_VIEW = "detail_view", "Otevřený detail nebo stránka"
    NAVIGATION = "navigation", "Klik na navigaci"


class PubReachDaily(models.Model):
    """How often a pub was seen, opened or navigated to on one Prague day.

    Kept for good, it is the number a pub sees in the pilot. ``source`` says where
    a web visit came from (``google``, ``direct``, ...) and is empty in the app.
    ``visitors`` counts distinct app accounts that day; the web counts no people.
    """

    class Channel(models.TextChoices):
        APP = "app", "Appka"
        WEB = "web", "Web"

    cache_key = models.CharField(max_length=12, verbose_name="Klíč místa (technické)")
    day = models.DateField(db_index=True, verbose_name="Den")
    channel = models.CharField(max_length=8, choices=Channel.choices, verbose_name="Kanál")
    metric = models.CharField(max_length=20, choices=PubReach.choices, verbose_name="Metrika")
    source = models.CharField(max_length=16, blank=True, default="", verbose_name="Zdroj")
    count = models.PositiveIntegerField(default=0, verbose_name="Počet")
    visitors = models.PositiveIntegerField(default=0, verbose_name="Návštěvníci")

    class Meta:
        verbose_name = "dosah hospody za den"
        verbose_name_plural = "dosah hospod"
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "day", "channel", "metric", "source"],
                name="pub_reach_daily_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{czech_day(self.day)}, {self.get_metric_display()}: {self.count}"


class PubReachVisitor(models.Model):
    """One app account that saw, opened or navigated to a pub on one day.

    Distinct visitors over any range are COUNT(DISTINCT visitor) over these rows,
    so they are right for a month without double counting someone who came back.
    ``visitor`` is a keyed hash of the account, never the account itself; account
    deletion removes its rows. Rows older than ``PUB_REACH_VISITOR_RETENTION_DAYS``
    are pruned, the daily counts stay.
    """

    cache_key = models.CharField(max_length=12)
    day = models.DateField(db_index=True)
    metric = models.CharField(max_length=20, choices=PubReach.choices)
    visitor = models.BigIntegerField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cache_key", "day", "metric", "visitor"],
                name="pub_reach_visitor_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"PubReachVisitor({self.cache_key} {self.day} {self.metric})"


class BreweryInterest(models.Model):
    brewery = models.CharField("Pivovar", max_length=150)
    name = models.CharField("Jméno", max_length=150)
    email = models.EmailField("E-mail", unique=True)
    note = models.TextField("Poznámka", max_length=1000, blank=True)
    created_at = models.DateTimeField("Odesláno", auto_now_add=True)

    class Meta:
        verbose_name = "Zájemce o report čepu"
        verbose_name_plural = "Zájemci o report čepu"

    def __str__(self) -> str:
        return self.brewery


class WebStatsDaily(models.Model):
    """Page views, store taps and new brewery enquiries on one Prague day.

    Only the page, its language, where the visit came from, the campaign of the
    link and the kind of device are counted. ``path`` is kept for public content
    pages (a pub, a beer, a city) and is empty elsewhere, so no invite or profile
    address lands here. Nothing about the visitor is stored, so it counts visits,
    not people.
    """

    class Metric(models.TextChoices):
        VIEW = "view", "Zobrazení stránky"
        STORE_IOS = "store_ios", "Klik na App Store"
        STORE_ANDROID = "store_android", "Klik na Google Play"
        BREWERY_INTEREST = "brewery_interest", "Zájem o report čepu"

    day = models.DateField(db_index=True, verbose_name="Den")
    page = models.CharField(max_length=48, verbose_name="Stránka")
    path = models.CharField(max_length=160, blank=True, default="", verbose_name="Adresa stránky")
    lang = models.CharField(max_length=2, verbose_name="Jazyk")
    metric = models.CharField(max_length=16, choices=Metric.choices, verbose_name="Metrika")
    source = models.CharField(max_length=16, verbose_name="Zdroj")
    referrer = models.CharField(max_length=100, blank=True, default="", verbose_name="Odkud přišel")
    campaign = models.CharField(max_length=48, blank=True, default="", verbose_name="Kampaň")
    device = models.CharField(max_length=8, verbose_name="Zařízení")
    count = models.PositiveIntegerField(default=0, verbose_name="Počet")

    class Meta:
        verbose_name = "Web analytika"
        verbose_name_plural = "Web analytika"
        constraints = [
            models.UniqueConstraint(
                fields=["day", "page", "path", "lang", "metric", "source", "referrer", "campaign", "device"],
                name="web_stats_daily_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"{czech_day(self.day)}, {self.page}, {self.get_metric_display()}: {self.count}"


class SearchConsoleDaily(models.Model):
    """Google search results for na-pivo.cz on one day, copied from Search Console.

    ``kind`` is ``total`` (the whole site, ``key`` empty), ``query`` or ``page``.
    Google keeps 16 months; the copy here stays. Days are Pacific time, as Google
    reports them.
    """

    class Kind(models.TextChoices):
        TOTAL = "total", "Total"
        QUERY = "query", "Query"
        PAGE = "page", "Page"

    day = models.DateField(db_index=True)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    key = models.CharField(max_length=300, blank=True, default="")
    clicks = models.PositiveIntegerField(default=0)
    impressions = models.PositiveIntegerField(default=0)
    position = models.FloatField(default=0)
    synced_at = models.DateTimeField()

    class Meta:
        verbose_name = "Search Console day"
        verbose_name_plural = "Search Console days"
        indexes = [models.Index(fields=["kind", "day"])]

    def __str__(self) -> str:
        return f"SearchConsoleDaily({self.day} {self.kind} {self.key!r} {self.impressions}/{self.clicks})"
