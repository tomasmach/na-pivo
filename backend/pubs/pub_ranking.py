"""Pub ranking from the stars people give pubs.

``refresh_pub_ranking`` rebuilds one ``PubRanking`` row per pub cell with stars.
The worker calls it every tick next to the beer ranking and it does the work at
most once an hour. Only stars and pub tags count, each account once per pub; the
private thumbs verdict, tag and note never leave the account.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from pubs.beer_ranking import (
    EARLY_MIN_RATERS,
    EARLY_UNTIL_BEERS,
    POURING_FRESH_DAYS,
    RANKING_MIN_RATERS,
    REFRESH_EVERY,
    _monday,
)
from pubs.models import (
    PUB_RATING_TAGS,
    Account,
    PubBeerBrand,
    PubBeerProduct,
    PubRanking,
    PubRating,
)
from pubs.web.places import is_private_pub, municipality


def is_early() -> bool:
    return (
        PubRanking.objects.filter(rating_count__gte=RANKING_MIN_RATERS).count() < EARLY_UNTIL_BEERS
    )


def _top_tag(counts: Counter) -> str:
    ranked = sorted(
        (tag for tag in counts if tag in PUB_RATING_TAGS and counts[tag]),
        key=lambda tag: (-counts[tag], PUB_RATING_TAGS.index(tag)),
    )
    return ranked[0] if ranked else ""


def _brands(cache_keys: list[str], now: datetime) -> dict[str, str]:
    """The brewery each pub pours most beers of, the latest confirmed one on a tie."""

    since = now - timedelta(days=POURING_FRESH_DAYS)
    scores: dict[str, dict[str, tuple[int, datetime]]] = {}

    def note(cache_key: str, brand: str, products: int, seen: datetime) -> None:
        count, latest = scores.setdefault(cache_key, {}).get(brand, (0, seen))
        scores[cache_key][brand] = (count + products, max(latest, seen))

    for start in range(0, len(cache_keys), 500):
        chunk = cache_keys[start : start + 500]
        for cache_key, brand, seen in PubBeerBrand.objects.filter(
            cache_key__in=chunk, active=True, last_seen_at__gte=since
        ).values_list("cache_key", "brand_name", "last_seen_at"):
            note(cache_key, brand, 0, seen)
        for cache_key, brand, seen in PubBeerProduct.objects.filter(
            cache_key__in=chunk, active=True, last_seen_at__gte=since
        ).values_list("cache_key", "brand_name", "last_seen_at"):
            note(cache_key, brand, 1, seen)
    return {
        cache_key: max(brands, key=lambda brand: brands[brand])
        for cache_key, brands in scores.items()
        if brands
    }


def refresh_pub_ranking(now: datetime | None = None, *, force: bool = False) -> int | None:
    """Rebuild the pub ranking rows. Returns how many pubs it ranked, or None when it was fresh."""

    from pubs.api.pub_beers_views import _places, city_name
    from pubs.api.views import _globally_reported_pub_cache_keys

    now = now or timezone.now()
    latest = (
        PubRanking.objects.order_by("-computed_at").values_list("computed_at", flat=True).first()
    )
    if not force and latest is not None and latest > now - REFRESH_EVERY:
        return None

    per_pub: dict[str, dict] = {}
    rows = PubRating.objects.filter(
        stars__isnull=False, account__status=Account.Status.ACTIVE
    ).values_list("cache_key", "stars", "tags", "name", "lat", "lng")
    for cache_key, stars, tags, name, lat, lng in rows.iterator(chunk_size=2000):
        if not 1 <= stars <= 5:
            continue
        pub = per_pub.setdefault(
            cache_key,
            {
                "ratings": [],
                "stars": [0] * 5,
                "tags": Counter(),
                "names": Counter(),
                "at": (lat, lng),
            },
        )
        pub["ratings"].append(stars)
        pub["stars"][5 - stars] += 1
        pub["tags"].update(
            tag for tag in (tags if isinstance(tags, list) else []) if tag in PUB_RATING_TAGS
        )
        if name:
            pub["names"][name] += 1

    for cache_key in _globally_reported_pub_cache_keys(set(per_pub)):
        del per_pub[cache_key]
    places = _places(sorted(per_pub))
    names: dict[str, str] = {}
    for cache_key, pub in list(per_pub.items()):
        place = places.get(cache_key)
        name = place["name"] if place and place["name"] else ""
        name = name or (pub["names"].most_common(1)[0][0] if pub["names"] else "")
        # A home tap is someone's flat: it never goes on a public list.
        if is_private_pub(name):
            del per_pub[cache_key]
        else:
            names[cache_key] = name
    keys = sorted(per_pub)
    brands = _brands(keys, now)

    rated = [
        (cache_key, sum(pub["ratings"]) / len(pub["ratings"]), len(pub["ratings"]))
        for cache_key, pub in per_pub.items()
    ]
    min_raters = RANKING_MIN_RATERS
    if sum(1 for _, _, count in rated if count >= RANKING_MIN_RATERS) < EARLY_UNTIL_BEERS:
        min_raters = EARLY_MIN_RATERS
    qualified = sorted(
        (item for item in rated if item[2] >= min_raters),
        key=lambda item: (-item[1], -item[2], names[item[0]], item[0]),
    )
    ranks = {cache_key: index + 1 for index, (cache_key, _, _) in enumerate(qualified)}

    monday = _monday(timezone.localdate(now))
    existing = {row.cache_key: row for row in PubRanking.objects.filter(cache_key__in=keys)}
    to_create: list[PubRanking] = []
    to_update: list[PubRanking] = []
    for cache_key, pub in per_pub.items():
        row = existing.get(cache_key)
        if row is None:
            row = PubRanking(cache_key=cache_key, computed_at=now)
            to_create.append(row)
        else:
            to_update.append(row)
        if row.week_start != monday:
            row.last_week_rank = row.rank if row.week_start == monday - timedelta(days=7) else None
            row.week_start = monday
        place = places.get(cache_key)
        row.name = names[cache_key]
        row.city = municipality(city_name(place["city"])) if place else ""
        row.lat, row.lng = (place["lat"], place["lng"]) if place else pub["at"]
        row.rank = ranks.get(cache_key)
        row.rating_count = len(pub["ratings"])
        row.rating_avg = sum(pub["ratings"]) / row.rating_count
        row.stars = pub["stars"]
        row.tag_counts = dict(pub["tags"])
        row.top_tag = _top_tag(pub["tags"])
        row.brand_name = brands.get(cache_key, "")
        row.computed_at = now

    with transaction.atomic():
        PubRanking.objects.exclude(cache_key__in=keys).delete()
        PubRanking.objects.bulk_create(to_create, batch_size=500)
        PubRanking.objects.bulk_update(
            to_update,
            [
                "name",
                "city",
                "lat",
                "lng",
                "rank",
                "last_week_rank",
                "week_start",
                "rating_count",
                "rating_avg",
                "stars",
                "tag_counts",
                "top_tag",
                "brand_name",
                "computed_at",
            ],
            batch_size=500,
        )
    return len(ranks)


def ranked_cities() -> list[dict]:
    """Cities with a ranked pub, the most pubs first."""

    rows = (
        PubRanking.objects.filter(rank__isnull=False)
        .exclude(city="")
        .values("city")
        .annotate(count=Count("id"))
        .order_by("-count", "city")
    )
    return [{"name": row["city"], "count": row["count"]} for row in rows]


def pub_ranking_item(row: PubRanking, position: int, *, in_city: bool = False) -> dict:
    stars = row.stars if isinstance(row.stars, list) and len(row.stars) == 5 else [0] * 5
    total = sum(stars)
    move = None
    if not in_city and row.rank is not None and row.last_week_rank is not None:
        move = row.last_week_rank - row.rank
    return {
        "cache_key": row.cache_key,
        "name": row.name,
        "city": row.city or None,
        "lat": row.lat,
        "lng": row.lng,
        "rating_avg": round(row.rating_avg, 2) if row.rating_avg is not None else None,
        "rating_count": row.rating_count,
        "rank": row.rank,
        "position": position,
        "move": move,
        "stars": [round(count / total, 3) if total else 0.0 for count in stars],
        "top_tag": row.top_tag or None,
        "brand_name": row.brand_name or None,
    }
