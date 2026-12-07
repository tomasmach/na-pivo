"""Yearly beer recap for ``GET /v1/me/wrapped/<year>`` (Pivní rok 2026).

Read-only aggregation of one account's counted beers into the cards of
docs/wrapped-2026/README.md. A counted beer is the account's own non-suspect
``beer`` row whose 04:00 Europe/Prague drinking day falls in the year, the same
day the app's ``drinkingDayKey`` and ``/v1/me/stats`` use. Drinks outside a pub
(``cache_key`` null, the app's ``ctx:*`` sittings) count to beers, litres and
evenings, never to pubs.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from itertools import chain, groupby
from operator import itemgetter
from zoneinfo import ZoneInfo

from django.db.models import Count, QuerySet
from django.db.models.functions import ExtractHour, TruncDate
from django.utils import timezone

from pubs.models import Account, CanonicalPub, DrinkLog, PubDirectory, PubVisit

from . import wrapped_ranks
from .stats import drinking_day

WRAPPED_YEAR = 2026

UNKNOWN_VOLUME_ML = 500
ONE_NIGHT_MAX_BEERS = 4
EVENINGS_CARD_MIN_EVENINGS = 3
PUB_CARD_MIN_EVENINGS = 2
BEER_CARD_MIN_BEERS = 5
BEER_CARD_MAX_OTHERS = 2
CREW_CARD_MIN_SHARED_EVENINGS = 1
NIGHT_CARD_MIN_EVENINGS = 3

NA_JEDNO_MAX_BEERS = 4
PARTAK_MIN_SHARED_EVENINGS = 2
PARTAK_MIN_SHARED_PERCENT = 40
STAMGAST_MIN_PUB_EVENINGS = 3
STAMGAST_MIN_PUB_PERCENT = 50
KLASIK_MIN_TOP_BEER_PERCENT = 60
OCHUTNAVAC_MIN_KINDS = 8
OCHUTNAVAC_MIN_KINDS_WITH_SPREAD = 5
OCHUTNAVAC_MAX_TOP_BEER_PERCENT = 35
OBJEVITEL_MIN_PUBS = 8
OBJEVITEL_MIN_CITIES = 3
OBJEVITEL_MIN_PUBS_WITH_SHARE = 5
OBJEVITEL_MIN_PUBS_PERCENT = 60

_PRAGUE = ZoneInfo("Europe/Prague")


@dataclass
class _Pub:
    name: str = ""
    city: str = ""
    beers: int = 0
    last_seq: int = 0
    days: set[date] = field(default_factory=set)


@dataclass
class _Beer:
    count: int = 0
    last_seq: int = 0
    spellings: Counter[str] = field(default_factory=Counter)
    spelling_seq: dict[str, int] = field(default_factory=dict)

    def add(self, spelling: str, seq: int) -> None:
        self.count += 1
        self.last_seq = seq
        self.spellings[spelling] += 1
        self.spelling_seq[spelling] = seq

    @property
    def name(self) -> str:
        return max(self.spellings, key=lambda s: (self.spellings[s], self.spelling_seq[s]))


def _year_bounds(year: int) -> tuple[datetime, datetime]:
    start = datetime.combine(date(year, 1, 1), time(hour=4), tzinfo=_PRAGUE)
    end = datetime.combine(date(year + 1, 1, 1), time(hour=4), tzinfo=_PRAGUE)
    return start, end


def _counted_beers(drinks: QuerySet, start: datetime, end: datetime) -> QuerySet:
    return drinks.filter(
        drink_type=DrinkLog.DrinkType.BEER,
        is_suspect=False,
        drank_at__gte=start,
        drank_at__lt=end,
    )


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def _kind_key(beer_name: str, product_key: str, product_by_name: Mapping[str, str]) -> str:
    folded = _fold(beer_name)
    return product_key or product_by_name.get(folded) or f"name:{folded}"


def _reaches(part: int, whole: int, percent: int) -> bool:
    return part * 100 >= whole * percent


def wrapped_type(
    *,
    beers: int,
    evenings: int,
    shared_evenings: int,
    top_pub_evenings: int,
    top_beer_count: int,
    kinds: int,
    pubs: int,
    cities: int,
) -> str:
    """The one recap type; the first matching rule wins."""

    if beers == 0:
        return "pohodar"
    if beers <= NA_JEDNO_MAX_BEERS:
        return "na-jedno"
    if shared_evenings >= PARTAK_MIN_SHARED_EVENINGS and _reaches(
        shared_evenings, evenings, PARTAK_MIN_SHARED_PERCENT
    ):
        return "partak"
    if top_pub_evenings >= STAMGAST_MIN_PUB_EVENINGS and _reaches(
        top_pub_evenings, evenings, STAMGAST_MIN_PUB_PERCENT
    ):
        return "stamgast"
    if _reaches(top_beer_count, beers, KLASIK_MIN_TOP_BEER_PERCENT):
        return "klasik"
    if kinds >= OCHUTNAVAC_MIN_KINDS or (
        kinds >= OCHUTNAVAC_MIN_KINDS_WITH_SPREAD
        and not _reaches(top_beer_count, beers, OCHUTNAVAC_MAX_TOP_BEER_PERCENT)
    ):
        return "ochutnavac"
    if (
        pubs >= OBJEVITEL_MIN_PUBS
        or cities >= OBJEVITEL_MIN_CITIES
        or (pubs >= OBJEVITEL_MIN_PUBS_WITH_SHARE and _reaches(pubs, evenings, OBJEVITEL_MIN_PUBS_PERCENT))
    ):
        return "objevitel"
    return "pohodar"


def _city_count(pubs: dict[str, _Pub]) -> int:
    cities = {key: pub.city for key, pub in pubs.items()}
    for model in (PubDirectory, CanonicalPub):
        missing = [key for key, city in cities.items() if not _fold(city)]
        if not missing:
            break
        rows = (
            model.objects.filter(cache_key__in=missing)
            .exclude(city="")
            .order_by("id")
            .values_list("cache_key", "city")
        )
        for cache_key, city in rows:
            if not _fold(cities[cache_key]):
                cities[cache_key] = city
    return len({_fold(city) for city in cities.values()} - {""})


def _shared_days(
    account: Account,
    friend_ids: Collection[int],
    my_pub_days: set[tuple[str, date]],
    evening_days: set[date],
    start: datetime,
    end: datetime,
) -> dict[int, set[date]]:
    if not friend_ids or not evening_days:
        return {}
    presence = set(my_pub_days)
    my_visits = PubVisit.objects.filter(
        account=account, started_at__gte=start, started_at__lt=end
    ).values_list("cache_key", "started_at")
    for cache_key, started_at in my_visits:
        day = drinking_day(started_at)
        if day in evening_days:
            presence.add((cache_key, day))
    if not presence:
        return {}

    pub_keys = {cache_key for cache_key, _ in presence}
    friend_beers = _counted_beers(
        DrinkLog.objects.filter(account_id__in=friend_ids, cache_key__in=pub_keys), start, end
    ).values_list("account_id", "cache_key", "drank_at")
    friend_visits = PubVisit.objects.filter(
        account_id__in=friend_ids,
        cache_key__in=pub_keys,
        started_at__gte=start,
        started_at__lt=end,
    ).values_list("account_id", "cache_key", "started_at")
    shared: dict[int, set[date]] = {}
    for friend_id, cache_key, at in chain(friend_beers, friend_visits):
        day = drinking_day(at)
        if (cache_key, day) in presence:
            shared.setdefault(friend_id, set()).add(day)
    return shared


def compute_wrapped(
    account: Account,
    *,
    year: int = WRAPPED_YEAR,
    exclude_client_ids: Collection[uuid.UUID] = (),
    friend_names: Mapping[int, str] | None = None,
) -> dict:
    """Aggregate ``account``'s counted beers of ``year`` into the recap payload.

    ``exclude_client_ids`` leaves out drinks the device already removed while
    their DELETE is still queued. ``friend_names`` maps the friends who may
    appear on the crew card (accepted, active, unblocked and sharing) to the
    name the card shows. Every key is always present; a card the person has no
    data for is null.
    """

    start, end = _year_bounds(year)
    drinks = _counted_beers(account.drinks.all(), start, end)
    if exclude_client_ids:
        drinks = drinks.exclude(client_id__in=exclude_client_ids)
    rows = list(
        drinks.order_by("drank_at", "id").values_list(
            "cache_key",
            "name",
            "city",
            "beer_name",
            "beer_product_key",
            "volume_ml",
            "price_czk",
            "drank_at",
        )
    )
    product_by_name = {_fold(row[3]): row[4] for row in rows if row[4]}

    beers = 0
    outside_beers = 0
    total_ml = 0
    spend: int | None = None
    day_beers: Counter[date] = Counter()
    month_beers: Counter[int] = Counter()
    day_pub_beers: dict[date, Counter[str]] = {}
    day_pub_last: dict[date, dict[str, int]] = {}
    pubs: dict[str, _Pub] = {}
    kinds: dict[str, _Beer] = {}

    for seq, (cache_key, pub_name, city, beer_name, product_key, volume_ml, price_czk, drank_at) in enumerate(rows):
        day = drinking_day(drank_at)
        beers += 1
        total_ml += volume_ml or UNKNOWN_VOLUME_ML
        if price_czk is not None:
            spend = (spend or 0) + price_czk
        day_beers[day] += 1
        month_beers[day.month] += 1
        spelling = beer_name.strip()
        kind_key = _kind_key(beer_name, product_key, product_by_name)
        kinds.setdefault(kind_key, _Beer()).add(spelling, seq)

        if cache_key is None:
            outside_beers += 1
            continue
        pub = pubs.setdefault(cache_key, _Pub())
        pub.beers += 1
        pub.last_seq = seq
        pub.days.add(day)
        if pub_name.strip():
            pub.name = pub_name.strip()
        if city.strip():
            pub.city = city.strip()
        day_pub_beers.setdefault(day, Counter())[cache_key] += 1
        day_pub_last.setdefault(day, {})[cache_key] = seq

    evenings = len(day_beers)
    evening_days = set(day_beers)

    one_night = None
    if 1 <= beers <= ONE_NIGHT_MAX_BEERS and evenings == 1 and len(pubs) == 1 and outside_beers == 0:
        (only_day,) = evening_days
        (only_pub,) = pubs.values()
        one_night = {"day": only_day.isoformat(), "pub": only_pub.name}

    evenings_card = None
    if evenings >= EVENINGS_CARD_MIN_EVENINGS:
        weekday_evenings = [0] * 7
        weekday_beers = [0] * 7
        for day, count in day_beers.items():
            weekday_evenings[day.weekday()] += 1
            weekday_beers[day.weekday()] += count
        evenings_card = {
            "count": evenings,
            "by_weekday": weekday_evenings,
            "top_weekday": max(range(7), key=lambda wd: (weekday_evenings[wd], weekday_beers[wd], -wd)),
            "top_month": max(month_beers, key=lambda month: (month_beers[month], -month)),
        }

    top_pub_key = max(pubs, key=lambda k: (len(pubs[k].days), pubs[k].beers, pubs[k].last_seq), default=None)
    top_pub = pubs[top_pub_key] if top_pub_key is not None else None
    cities = _city_count(pubs) if pubs else 0
    pub_card = None
    if top_pub is not None and len(top_pub.days) >= PUB_CARD_MIN_EVENINGS:
        pub_card = {
            "name": top_pub.name,
            "evenings": len(top_pub.days),
            "total_evenings": evenings,
            "pubs": len(pubs),
            "cities": cities,
        }

    ranked_kinds = sorted(kinds.values(), key=lambda k: (k.count, k.last_seq), reverse=True)
    top_kind_key = max(kinds, key=lambda k: (kinds[k].count, kinds[k].last_seq), default=None)
    beer_card = None
    if beers >= BEER_CARD_MIN_BEERS:
        top_beer, *other_kinds = ranked_kinds
        listed = other_kinds if len(other_kinds) <= BEER_CARD_MAX_OTHERS else other_kinds[:BEER_CARD_MAX_OTHERS]
        rest = other_kinds[len(listed):]
        beer_card = {
            "name": top_beer.name,
            "count": top_beer.count,
            "total": beers,
            "others": [{"name": kind.name, "count": kind.count} for kind in listed],
            "rest": {"kinds": len(rest), "count": sum(kind.count for kind in rest)} if rest else None,
        }

    shared = _shared_days(
        account,
        list(friend_names or {}),
        {(cache_key, day) for day, counts in day_pub_beers.items() for cache_key in counts},
        evening_days,
        start,
        end,
    )
    crew = None
    crew_candidates = {fid: days for fid, days in shared.items() if len(days) >= CREW_CARD_MIN_SHARED_EVENINGS}
    if crew_candidates:
        friend_id = max(crew_candidates, key=lambda fid: (len(crew_candidates[fid]), max(crew_candidates[fid]), -fid))
        crew = {"name": friend_names[friend_id], "evenings": len(crew_candidates[friend_id])}
    shared_evenings = len(set().union(*shared.values()))

    night = None
    if evenings >= NIGHT_CARD_MIN_EVENINGS:
        night_day = max(evening_days, key=lambda day: (day_beers[day], day))
        night_pubs = day_pub_beers.get(night_day)
        night_pub = None
        if night_pubs:
            key = max(night_pubs, key=lambda k: (night_pubs[k], day_pub_last[night_day][k]))
            night_pub = pubs[key].name
        night = {"pub": night_pub, "day": night_day.isoformat(), "beers": day_beers[night_day]}

    compare = None
    if beers:
        compare = wrapped_ranks.compare_year(
            year=year,
            beers=beers,
            evenings=evenings if evenings_card else 0,
            night_beers=night["beers"] if night else 0,
            kind_key=top_kind_key if beer_card else None,
            kind_count=beer_card["count"] if beer_card else 0,
            pub_key=top_pub_key if pub_card else None,
            pub_evenings=pub_card["evenings"] if pub_card else 0,
        )

    return {
        "year": year,
        "beers": beers,
        "evening_count": evenings,
        "liters": (total_ml + 250) // 500 / 2,
        "spend_czk": spend,
        "one_night": one_night,
        "evenings": evenings_card,
        "pub": pub_card,
        "beer": beer_card,
        "crew": crew,
        "night": night,
        "compare": compare,
        "type": wrapped_type(
            beers=beers,
            evenings=evenings,
            shared_evenings=shared_evenings,
            top_pub_evenings=len(top_pub.days) if top_pub is not None else 0,
            top_beer_count=ranked_kinds[0].count if ranked_kinds else 0,
            kinds=len(kinds),
            pubs=len(pubs),
            cities=cities,
        ),
    }


def refresh_wrapped_ranks(now: datetime | None = None, *, force: bool = False) -> int | None:
    """Store everyone's spreads behind the recap shares, counted the way the recap counts.

    The worker runs it every tick; it works at most once an hour. Returns how many
    spreads it stored, or None when they were fresh.
    """

    now = now or timezone.now()
    year = WRAPPED_YEAR
    if not force and wrapped_ranks.ranks_fresh(year, now):
        return None
    counted = _counted_beers(DrinkLog.objects.filter(account__status=Account.Status.ACTIVE), *_year_bounds(year))

    day_beers: Counter[tuple[int, date]] = Counter()
    pub_days: defaultdict[str, defaultdict[int, set[date]]] = defaultdict(lambda: defaultdict(set))
    per_hour = (
        counted.annotate(
            local_date=TruncDate("drank_at", tzinfo=_PRAGUE),
            local_hour=ExtractHour("drank_at", tzinfo=_PRAGUE),
        )
        .values("account_id", "cache_key", "local_date", "local_hour")
        .annotate(n=Count("id"))
        .values_list("account_id", "cache_key", "local_date", "local_hour", "n")
    )
    for account_id, cache_key, local_date, local_hour, n in per_hour.iterator(chunk_size=5000):
        day = local_date - timedelta(days=1) if local_hour < 4 else local_date
        day_beers[account_id, day] += n
        if cache_key is not None:
            pub_days[cache_key][account_id].add(day)

    beers: Counter[int] = Counter()
    evenings: Counter[int] = Counter()
    best_night: Counter[int] = Counter()
    for (account_id, _), n in day_beers.items():
        beers[account_id] += n
        evenings[account_id] += 1
        best_night[account_id] = max(best_night[account_id], n)
    pub_regulars = {pub: [len(days) for days in people.values()] for pub, people in pub_days.items()}

    beer_fans: defaultdict[str, list[int]] = defaultdict(list)
    per_name = (
        counted.values("account_id", "beer_name", "beer_product_key")
        .annotate(n=Count("id"))
        .order_by("account_id")
        .values_list("account_id", "beer_name", "beer_product_key", "n")
    )
    for _, group in groupby(per_name.iterator(chunk_size=5000), key=itemgetter(0)):
        rows = list(group)
        product_by_name = {_fold(name): key for _, name, key, _ in rows if key}
        kinds: Counter[str] = Counter()
        for _, name, key, n in rows:
            kinds[_kind_key(name, key, product_by_name)] += n
        for kind, n in kinds.items():
            beer_fans[kind].append(n)

    return wrapped_ranks.store_ranks(
        year,
        people={
            wrapped_ranks.BEERS: beers.values(),
            wrapped_ranks.EVENINGS: evenings.values(),
            wrapped_ranks.NIGHT: best_night.values(),
        },
        beer_fans=beer_fans,
        pub_regulars=pub_regulars,
        now=now,
    )
