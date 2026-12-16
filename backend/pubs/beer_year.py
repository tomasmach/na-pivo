"""Everyone's year of beers behind na-pivo.cz/pivni-rok-2026, stored by the worker at most every 3 hours.

A beer counts the way the app's own Pivní rok counts it (``pubs.api.wrapped``): a non-suspect ``beer``
row of an active account whose 04:00 Europe/Prague drinking day falls in the year. The page reads the
one stored row and never touches the drinks.

Only totals over many people are stored. A number about one beer, pub, city, month, weekday or day
is kept only when at least ``MIN_PEOPLE`` people make it up and none of them alone wrote more than a
third of it, so nobody can be told apart by it. A hidden number is not stored at all.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from django.db.models import Count
from django.db.models.functions import ExtractHour, TruncDate
from django.utils import timezone

from pubs.api.wrapped import _PRAGUE, WRAPPED_YEAR, _counted_beers, _fold, _year_bounds
from pubs.enrichment import names_match
from pubs.enrichment.coverage import coverage_country
from pubs.models import Account, BeerPage, BeerYear, DrinkLog, PubPriceSnapshot

YEAR = WRAPPED_YEAR
# Fewer people than this behind a number, and the page does not show it.
MIN_PEOPLE = 10
# Nor when one of them wrote more than this share of it.
MAX_ONE_PERSON_SHARE = 1 / 3
# Below this many people in the whole year the page waits instead of showing a year.
YEAR_MIN_PEOPLE = 100
TOP_BEERS = 10
TOP_CITIES = 10
TOP_PUBS = 10
PRICE_CITIES = 3
REFRESH_EVERY = timedelta(hours=3)


def shown(per_person: Counter) -> int | None:
    """The total of ``per_person`` (person -> count), or None when it would point at too few people."""

    total = sum(per_person.values())
    if len(per_person) < MIN_PEOPLE or not total or max(per_person.values()) > total * MAX_ONE_PERSON_SHARE:
        return None
    return total


def _drinking_days(counted) -> list[tuple[int, date, int]]:
    """(account, drinking day, beers): the drinking day starts at 04:00 like the app's diary."""

    per_hour = (
        counted.annotate(
            local_date=TruncDate("drank_at", tzinfo=_PRAGUE),
            local_hour=ExtractHour("drank_at", tzinfo=_PRAGUE),
        )
        .values("account_id", "local_date", "local_hour")
        .annotate(n=Count("id"))
        .values_list("account_id", "local_date", "local_hour", "n")
    )
    days: Counter[tuple[int, date]] = Counter()
    for account_id, local_date, local_hour, n in per_hour.iterator(chunk_size=5000):
        days[account_id, local_date - timedelta(days=1) if local_hour < 4 else local_date] += n
    return [(account_id, day, n) for (account_id, day), n in days.items()]


def _chart(groups: list[Counter]) -> list[int | None]:
    """Each group's total, or None like ``shown``.

    The year's total minus the shown groups gives away the hidden ones together, so while they would add up
    to a number ``shown`` hides, the smallest shown groups hide with them.
    """

    values = [shown(people) for people in groups]
    hidden: Counter = Counter()
    for people, value in zip(groups, values, strict=True):
        if value is None:
            hidden.update(people)
    for index in sorted((i for i, value in enumerate(values) if value is not None), key=lambda i: (values[i], i)):
        if not hidden or shown(hidden) is not None:
            break
        hidden.update(groups[index])
        values[index] = None
    return values


def _leader(groups: list[Counter], values: list[int | None]) -> int | None:
    """The group with the most of all, when its number is shown: a hidden one at the top leaves no claim."""

    totals = [sum(people.values()) for people in groups]
    top = max(range(len(groups)), key=lambda i: (totals[i], -i))
    return top if totals[top] and values[top] is not None else None


def _when(days: list[tuple[int, date, int]]) -> dict:
    """Weekday trips, beers per month and the day with the most beers."""

    weekday: list[Counter] = [Counter() for _ in range(7)]
    month: list[Counter] = [Counter() for _ in range(12)]
    by_day: dict[date, Counter] = defaultdict(Counter)
    for account_id, day, n in days:
        weekday[day.weekday()][account_id] += 1
        month[day.month - 1][account_id] += n
        by_day[day][account_id] += n
    weekdays = _chart(weekday)
    months = _chart(month)
    best_day = max(by_day, key=lambda day: (sum(by_day[day].values()), day), default=None)
    best = shown(by_day[best_day]) if best_day else None
    return {
        "weekdays": weekdays,
        "months": months,
        "top_weekday": _leader(weekday, weekdays),
        "top_month": _leader(month, months),
        "best_day": {"day": best_day.isoformat(), "beers": best} if best else None,
    }


def _top_beers(counted) -> dict:
    """The most written catalogue beers; a spelling the catalogue knows elsewhere counts to its beer."""

    rows = list(
        counted.values_list("beer_product_key", "beer_product_name", "beer_name", "account_id")
        .annotate(n=Count("id"))
        .order_by()
    )
    product_by_name: dict[str, Counter] = defaultdict(Counter)
    names: dict[str, Counter] = defaultdict(Counter)
    for product_key, product_name, beer_name, _, n in rows:
        if product_key:
            product_by_name[_fold(beer_name)][product_key] += n
            if product_name:
                names[product_key][product_name] += n
    per_kind: dict[str, Counter] = defaultdict(Counter)
    for product_key, _, beer_name, account_id, n in rows:
        known = product_by_name.get(_fold(beer_name))
        key = product_key or (known.most_common(1)[0][0] if known else f"name:{_fold(beer_name)}")
        per_kind[key][account_id] += n
    beers = sorted(
        ((key, total) for key, people in per_kind.items() if key in names and (total := shown(people)) is not None),
        key=lambda item: (-item[1], item[0]),
    )[:TOP_BEERS]
    pages = set(
        BeerPage.objects.filter(kind=BeerPage.Kind.BEER, key__in=[key for key, _ in beers]).values_list("key", flat=True)
    )
    listed = [
        {"key": key, "name": names[key].most_common(1)[0][0], "beers": total, "page": key in pages}
        for key, total in beers
    ]
    most = max(per_kind, key=lambda key: (sum(per_kind[key].values()), key), default=None)
    return {"top_beers": listed, "top_beer": listed[0] if listed and listed[0]["key"] == most else None}


def _in_czechia(pub: dict) -> bool:
    return pub["co"] == "CZ" or (not pub["co"] and pub["lat"] is not None and coverage_country(pub["lat"], pub["lng"]) == "cz")


def _places(counted) -> dict:
    """Czech cities and public pubs with the most beers, by the catalogue the pub pages use."""

    from pubs.web.pubs_data import catalogue

    data = catalogue()
    by_cell: dict[str, list[dict]] = defaultdict(list)
    for pub in data["pubs"]:
        by_cell[pub["k"]].append(pub)
    per_cell: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    for cache_key, name, account_id, n in (
        counted.filter(cache_key__isnull=False)
        .values_list("cache_key", "name", "account_id")
        .annotate(n=Count("id"))
        .order_by()
        .iterator(chunk_size=5000)
    ):
        per_cell[cache_key].append((name, account_id, n))

    per_city: dict[str, Counter] = defaultdict(Counter)
    pubs = []
    for cache_key, rows in per_cell.items():
        listed = [pub for pub in by_cell.get(cache_key, ()) if _in_czechia(pub)]
        if not listed:
            continue
        slugs = Counter(pub["c"] for pub in listed if pub["c"])
        if slugs:
            city_people = per_city[slugs.most_common(1)[0][0]]
            for _, account_id, n in rows:
                city_people[account_id] += n
        # Two businesses can share one cell: a beer is a pub's only under the pub's own name.
        per_pub: dict[int, Counter] = defaultdict(Counter)
        named: dict[str, int | None] = {}
        for name, account_id, n in rows:
            if name not in named:
                named[name] = next((i for i, pub in enumerate(listed) if names_match(pub["n"], name)), None)
            if named[name] is not None:
                per_pub[named[name]][account_id] += n
        for index, people in per_pub.items():
            pub = listed[index]
            if not pub["x"] and (total := shown(people)) is not None:
                city = data["cities"].get(pub["c"])
                pubs.append({"key": cache_key, "name": pub["n"], "city": city["name"] if city else "", "beers": total})
    cities = sorted(
        (
            {"slug": slug, "name": data["cities"][slug]["name"], "beers": total}
            for slug, people in per_city.items()
            if slug in data["cities"] and (total := shown(people)) is not None
        ),
        key=lambda city: (-city["beers"], city["name"]),
    )
    return {
        "cities": cities[:TOP_CITIES],
        "top_pubs": sorted(pubs, key=lambda pub: (-pub["beers"], pub["name"]))[:TOP_PUBS],
    }


def _prices(year: int) -> dict | None:
    """The /ceny median at the first and the last snapshot of the year, and the cheapest and dearest cities at the last."""

    snapshots = PubPriceSnapshot.objects.filter(day__year=year).defer("og_image_cs", "og_image_en")
    last = snapshots.order_by("-day").first()
    if last is None or not last.data.get("country"):
        return None
    first = snapshots.exclude(data__country=None).order_by("day").first()
    first_median = ((first.data if first else {}).get("country") or {}).get("median")
    cities = sorted(last.data.get("cities", []), key=lambda area: (area["median"], area["name"]))

    def area(row: dict) -> dict:
        return {"name": row["name"], "median": row["median"], "pubs": row["pubs"]}

    pick = min(PRICE_CITIES, len(cities) // 2)
    return {
        "first": {"day": first.day.isoformat(), "median": first_median} if first_median and first.day < last.day else None,
        "last": {"day": last.day.isoformat(), "median": last.data["country"]["median"], "pubs": last.data["country"]["pubs"]},
        "cheapest": [area(row) for row in cities[:pick]],
        "dearest": [area(row) for row in reversed(cities[-pick:])] if pick else [],
    }


def build_beer_year(year: int = YEAR, now: datetime | None = None) -> dict | None:
    """Everything the page shows, or None while the year has too few people to show anything."""

    now = now or timezone.now()
    counted = _counted_beers(DrinkLog.objects.filter(account__status=Account.Status.ACTIVE), *_year_bounds(year))
    days = _drinking_days(counted)
    people = len({account_id for account_id, _, _ in days})
    if people < YEAR_MIN_PEOPLE:
        return None
    beers = sum(n for _, _, n in days)
    evenings = len(days)
    _, end = _year_bounds(year)
    through = (min(timezone.localtime(now), end - timedelta(seconds=1)) - timedelta(hours=4)).date()
    return {
        "year": year,
        "through": through.isoformat(),
        "people": people,
        "beers": beers,
        "evenings": evenings,
        "pubs": counted.aggregate(pubs=Count("cache_key", distinct=True))["pubs"],
        "per_evening": round(beers / evenings, 1),
        **_when(days),
        **_top_beers(counted),
        **_places(counted),
        "prices": _prices(year),
    }


def refresh_beer_year(now: datetime | None = None, *, force: bool = False) -> bool:
    """Store the year again when it is older than ``REFRESH_EVERY``. Returns whether it did."""

    now = now or timezone.now()
    stored = BeerYear.objects.filter(year=YEAR).values_list("computed_at", flat=True).first()
    if not force and stored is not None and stored > now - REFRESH_EVERY:
        return False
    BeerYear.objects.update_or_create(year=YEAR, defaults={"computed_at": now, "data": build_beer_year(YEAR, now)})
    return True
