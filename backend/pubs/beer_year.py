"""Everyone's year of beers behind na-pivo.cz/pivni-rok-2026, stored by the worker at most every 3 hours.

The last count waits a drinking day after the year ends (``FINAL_AT``), because a phone sends the beers it wrote
offline only once someone opens the app. After it the stored year stays as it is: another count would show
exactly what an account deleted since then took away. So that the last count does not show it either, it still
counts the accounts deleted since the count before it, whose beers the page has already shown.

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

from django.db.models import Count, Q
from django.db.models.functions import ExtractHour, TruncDate
from django.utils import timezone

from pubs.api.wrapped import _PRAGUE, WRAPPED_YEAR, _counted_beers, _fold, _year_bounds
from pubs.enrichment import names_match
from pubs.enrichment.coverage import coverage_country
from pubs.identity import normalize_pub_name
from pubs.models import Account, BeerPage, BeerYear, DrinkLog, PubPriceSnapshot

YEAR = WRAPPED_YEAR
MIN_PEOPLE = 10
MAX_ONE_PERSON_SHARE = 1 / 3
YEAR_MIN_PEOPLE = 100
TOP_BEERS = 10
TOP_CITIES = 10
TOP_PUBS = 10
PRICE_CITIES = 3
REFRESH_EVERY = timedelta(hours=3)
FINAL_AT = _year_bounds(YEAR)[1] + timedelta(days=1)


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


def _hide_what_the_rest_gives_away(whole: Counter, parts: list[Counter], values: list[int | None]) -> list[int | None]:
    """``values`` of ``parts`` of a ``whole`` the page also shows, with more of them hidden when needed.

    The whole minus the shown parts is on the page too, so while that rest would be a number ``shown``
    hides, the smallest shown parts go into the rest and hide as well.
    """

    values = list(values)
    rest = whole.copy()
    for part, value in zip(parts, values, strict=True):
        if value is not None:
            rest.subtract(part)
    rest = +rest
    for index in sorted((i for i, value in enumerate(values) if value is not None), key=lambda i: (values[i], i)):
        if not rest or shown(rest) is not None:
            break
        rest.update(parts[index])
        values[index] = None
    return values


def _chart(groups: list[Counter]) -> list[int | None]:
    """Each group's total, or None; the groups add up to a total the page shows."""

    return _hide_what_the_rest_gives_away(sum(groups, Counter()), groups, [shown(people) for people in groups])


def _top(whole: Counter, candidates: dict, limit: int) -> list:
    """The keys of the largest shown ``candidates`` (key -> per person) that the shown ``whole`` cannot give away."""

    ranked = sorted(
        ((key, total) for key, people in candidates.items() if (total := shown(people)) is not None),
        key=lambda item: (-item[1], str(item[0])),
    )[:limit]
    values = _hide_what_the_rest_gives_away(whole, [candidates[key] for key, _ in ranked], [total for _, total in ranked])
    return [key for (key, _), value in zip(ranked, values, strict=True) if value is not None]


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
    if best is not None and months[best_day.month - 1] is None:
        best = None
    elif best is not None:
        (best,) = _hide_what_the_rest_gives_away(month[best_day.month - 1], [by_day[best_day]], [best])
    return {
        "weekdays": weekdays,
        "months": months,
        "top_weekday": _leader(weekday, weekdays),
        "top_month": _leader(month, months),
        "best_day": {"day": best_day.isoformat(), "beers": best} if best else None,
    }


def _top_beers(counted, year: Counter) -> dict:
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
    keys = _top(year, {key: people for key, people in per_kind.items() if key in names}, TOP_BEERS)
    pages = set(BeerPage.objects.filter(kind=BeerPage.Kind.BEER, key__in=keys).values_list("key", flat=True))
    listed = [
        {"key": key, "name": names[key].most_common(1)[0][0], "beers": sum(per_kind[key].values()), "page": key in pages}
        for key in keys
    ]
    most = max((sum(people.values()) for people in per_kind.values()), default=0)
    return {"top_beers": listed, "top_beer": listed[0] if listed and listed[0]["beers"] == most else None}


def _in_czechia(pub: dict) -> bool:
    return pub["co"] == "CZ" or (not pub["co"] and pub["lat"] is not None and coverage_country(pub["lat"], pub["lng"]) == "cz")


def _pub_of(listed: list[dict], name: str) -> int | None:
    """The pub of a cell a written name means: its exact name, else the only similar one."""

    similar = [index for index, pub in enumerate(listed) if names_match(pub["n"], name)]
    exact = [index for index in similar if normalize_pub_name(listed[index]["n"]) == normalize_pub_name(name)]
    if exact:
        return exact[0]
    return similar[0] if len(similar) == 1 else None


def _places(counted, year: Counter) -> dict:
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
    per_pub: dict[tuple[str, int], Counter] = defaultdict(Counter)
    pubs: dict[tuple[str, int], dict] = {}
    city_of: dict[tuple[str, int], str] = {}
    for cache_key, rows in per_cell.items():
        listed = [pub for pub in by_cell.get(cache_key, ()) if _in_czechia(pub)]
        if not listed:
            continue
        slugs = Counter(pub["c"] for pub in listed if pub["c"])
        slug = slugs.most_common(1)[0][0] if slugs else ""
        city = per_city[slug] if slug else Counter()
        named: dict[str, int | None] = {}
        for name, account_id, n in rows:
            city[account_id] += n
            if name not in named:
                named[name] = _pub_of(listed, name)
            if named[name] is not None and not listed[named[name]]["x"]:
                per_pub[cache_key, named[name]][account_id] += n
                pubs[cache_key, named[name]] = listed[named[name]]
                city_of[cache_key, named[name]] = slug
    top_pubs = _top(year, per_pub, TOP_PUBS)
    candidates = {}
    for slug, people in per_city.items():
        rest = people - sum((per_pub[key] for key in top_pubs if city_of[key] == slug), Counter())
        if slug in data["cities"] and (not rest or shown(rest) is not None):
            candidates[slug] = people
    cities = _top(year, candidates, TOP_CITIES)
    outside = [key for key in top_pubs if city_of[key] not in cities]
    kept = _hide_what_the_rest_gives_away(
        year - sum((per_city[slug] for slug in cities), Counter()),
        [per_pub[key] for key in outside],
        [sum(per_pub[key].values()) for key in outside],
    )
    top_pubs = [key for key in top_pubs if key not in outside or kept[outside.index(key)] is not None]
    return {
        "cities": [
            {"slug": slug, "name": data["cities"][slug]["name"], "beers": sum(per_city[slug].values())}
            for slug in cities
        ],
        "top_pubs": [
            {
                "key": key[0],
                "name": pubs[key]["n"],
                "city": data["cities"].get(city_of[key], {}).get("name", ""),
                "beers": sum(per_pub[key].values()),
            }
            for key in top_pubs
        ],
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


def build_beer_year(
    year: int = YEAR, now: datetime | None = None, keep_deleted_since: datetime | None = None
) -> dict | None:
    """Everything the page shows, or None while the year has too few people to show anything.

    Accounts deleted after ``keep_deleted_since`` count as if they were still here.
    """

    now = now or timezone.now()
    accounts = Q(account__status=Account.Status.ACTIVE)
    if keep_deleted_since:
        accounts |= Q(account__status=Account.Status.PENDING_DELETION, account__deleted_at__gt=keep_deleted_since)
    counted = _counted_beers(DrinkLog.objects.filter(accounts), *_year_bounds(year))
    days = _drinking_days(counted)
    people = len({account_id for account_id, _, _ in days})
    if people < YEAR_MIN_PEOPLE:
        return None
    year_beers: Counter = Counter()
    for account_id, _, n in days:
        year_beers[account_id] += n
    beers = sum(year_beers.values())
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
        **_top_beers(counted, year_beers),
        **_places(counted, year_beers),
        "prices": _prices(year),
    }


def is_over(at: datetime) -> bool:
    """Whether the year's last drinking day has ended at ``at``."""

    return at >= _year_bounds(YEAR)[1]


def is_final(computed_at: datetime) -> bool:
    """Whether a year stored at ``computed_at`` is the last count."""

    return computed_at >= FINAL_AT


def _is_due(now: datetime, computed_at: datetime | None) -> bool:
    if is_over(now):
        return is_final(now) and (computed_at is None or not is_final(computed_at))
    return computed_at is None or computed_at <= now - REFRESH_EVERY


def refresh_beer_year(now: datetime | None = None, *, force: bool = False) -> bool:
    """Store the year again when it is older than ``REFRESH_EVERY``, and once more from ``FINAL_AT`` on.

    Returns whether it stored the year.
    """

    now = now or timezone.now()
    stored = BeerYear.objects.filter(year=YEAR).values("computed_at", "data").first()
    if not force and not _is_due(now, stored["computed_at"] if stored else None):
        return False
    shown_at = stored["computed_at"] if stored and stored["data"] and is_over(now) else None
    data = build_beer_year(YEAR, now, keep_deleted_since=shown_at)
    BeerYear.objects.update_or_create(year=YEAR, defaults={"computed_at": now, "data": data})
    return True
