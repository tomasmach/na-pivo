"""
Where one recap stands among everyone's year (Pivní rok, "you vs everyone").

Only shares of people leave this module: "top 5 % of 4 524". No other
account's numbers, names or ids are ever returned or stored. The worker stores
everyone's spreads at most once an hour, so opening a recap reads a few small
rows and never scans everyone's drinks.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q

from pubs.models import WrappedRank

# A comparison shows only when it praises: the person is in the top quarter.
RANK_MAX_TOP_PERCENT = 25
# ...and only among enough people for a share to mean something.
RANK_MIN_PEOPLE = 100
# A single pub rarely sees a hundred different people a year.
PUB_RANK_MIN_PEOPLE = 30
REFRESH_EVERY = timedelta(hours=1)

BEERS = "beers"
EVENINGS = "evenings"
NIGHT = "night"
BEER_FANS = "beer_fans"
PUB_REGULARS = "pub_regulars"


def _top(value: int, spread: list[list[int]] | None, min_people: int) -> dict | None:
    """The share of everyone counted who reached at least ``value``, rounded up, or None when it would not praise."""
    spread = spread or []
    people = sum(count for _, count in spread)
    if value <= 0 or people < min_people:
        return None
    reached = max(1, sum(count for at, count in spread if at >= value))
    top = -(-reached * 10_000 // people) / 100
    if top > RANK_MAX_TOP_PERCENT:
        return None
    return {"top_percent": top, "people": people}


def compare_year(
    *,
    year: int,
    beers: int,
    evenings: int,
    night_beers: int,
    kind_key: str | None,
    kind_count: int,
    pub_key: str | None,
    pub_evenings: int,
) -> dict:
    """Shares for the recap's cards from the stored spreads; a card without one gets None."""

    wanted = Q(measure__in=[BEERS, EVENINGS, NIGHT], subject="")
    if kind_key:
        wanted |= Q(measure=BEER_FANS, subject=kind_key)
    if pub_key:
        wanted |= Q(measure=PUB_REGULARS, subject=pub_key)
    spreads = dict(WrappedRank.objects.filter(wanted, year=year).values_list("measure", "spread"))

    return {
        "beers": _top(beers, spreads.get(BEERS), RANK_MIN_PEOPLE),
        "evenings": _top(evenings, spreads.get(EVENINGS), RANK_MIN_PEOPLE),
        "night": _top(night_beers, spreads.get(NIGHT), RANK_MIN_PEOPLE),
        "beer_fans": _top(kind_count, spreads.get(BEER_FANS), RANK_MIN_PEOPLE),
        "pub_regulars": _top(pub_evenings, spreads.get(PUB_REGULARS), PUB_RANK_MIN_PEOPLE),
    }


def ranks_fresh(year: int, now: datetime) -> bool:
    latest = (
        WrappedRank.objects.filter(year=year).order_by("-computed_at").values_list("computed_at", flat=True).first()
    )
    return latest is not None and latest > now - REFRESH_EVERY


def _spread(values: Iterable[int]) -> list[list[int]]:
    return sorted([value, people] for value, people in Counter(values).items())


def store_ranks(
    year: int,
    *,
    people: Mapping[str, Iterable[int]],
    beer_fans: Mapping[str, list[int]],
    pub_regulars: Mapping[str, list[int]],
    now: datetime,
) -> int:
    """Replace the year's spreads. ``people`` maps a whole-year measure to everyone's values.

    Beers and pubs with too few people never show a share, so they are not stored.
    Returns how many spreads it stored.
    """

    rows = [
        WrappedRank(year=year, measure=measure, subject="", spread=_spread(values), computed_at=now)
        for measure, values in people.items()
    ]
    for measure, subjects, min_people in (
        (BEER_FANS, beer_fans, RANK_MIN_PEOPLE),
        (PUB_REGULARS, pub_regulars, PUB_RANK_MIN_PEOPLE),
    ):
        rows += [
            WrappedRank(year=year, measure=measure, subject=subject, spread=_spread(values), computed_at=now)
            for subject, values in subjects.items()
            if len(values) >= min_people
        ]
    with transaction.atomic():
        WrappedRank.objects.filter(year=year).delete()
        WrappedRank.objects.bulk_create(rows, batch_size=500)
    return len(rows)
