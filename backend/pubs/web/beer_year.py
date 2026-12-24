"""/pivni-rok-2026: the year of everyone who writes beers into Na pivo, from the row ``pubs.beer_year`` stores.

A request reads that one row, kept in the worker's cache for ``PAGE_CACHE_SECONDS``, and draws the rest.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.utils import formats, timezone
from django.utils.html import conditional_escape
from django.utils.safestring import mark_safe
from django.utils.translation import gettext, pgettext

from pubs.beer_pages import page_path
from pubs.beer_year import FINAL_AT, MIN_PEOPLE, YEAR, is_final
from pubs.home_views import AUTHOR, DATA_LICENSE_PATH, organization_ref
from pubs.models import BeerPage, BeerYear
from pubs.price_map import city_slug
from pubs.web.dates import time_tag, with_times
from pubs.web.pages import render_page, web_page
from pubs.web.places import place_name, pub_name
from pubs.web.public_common import (
    PAGE_CACHE_SECONDS,
    breadcrumbs,
    decimal,
    og_png,
    og_version,
    pub_url,
    public_cache,
    structured,
    thousands,
    throttle_wait,
    too_many,
)
from pubs.web.routes import web_reverse
from pubs.web.words import plural
from pubs.web_views import _MONTHS

CAMPAIGN = "beer-year-cz"
_TALLY_UNITS = (10, 100, 1000, 10_000, 100_000)
_TALLY_MAX_MARKS = 150
_TALLY_GROUPS_PER_ROW = 12
_GROUP_WIDTH = 46
_ROW_HEIGHT = 64


def _stored() -> dict | None:
    def read() -> dict:
        row = BeerYear.objects.filter(year=YEAR).values("data", "computed_at").first()
        return {"row": row}

    return cache.get_or_set(f"web:beer-year:{YEAR}", read, PAGE_CACHE_SECONDS)["row"]


def _weekdays() -> list[tuple[str, str, str]]:
    """Short label, "on that day" and "to that day" for Monday to Sunday."""

    return [
        (pgettext("short weekday", "Po"), gettext("v pondělí"), pgettext("fell on", "pondělí")),
        (pgettext("short weekday", "Út"), gettext("v úterý"), pgettext("fell on", "úterý")),
        (pgettext("short weekday", "St"), gettext("ve středu"), pgettext("fell on", "středu")),
        (pgettext("short weekday", "Čt"), gettext("ve čtvrtek"), pgettext("fell on", "čtvrtek")),
        (pgettext("short weekday", "Pá"), gettext("v pátek"), pgettext("fell on", "pátek")),
        (pgettext("short weekday", "So"), gettext("v sobotu"), pgettext("fell on", "sobotu")),
        (pgettext("short weekday", "Ne"), gettext("v neděli"), pgettext("fell on", "neděli")),
    ]


def _in_month(index: int) -> str:
    return (
        gettext("v lednu"), gettext("v únoru"), gettext("v březnu"), gettext("v dubnu"), gettext("v květnu"),
        gettext("v červnu"), gettext("v červenci"), gettext("v srpnu"), gettext("v září"), gettext("v říjnu"),
        gettext("v listopadu"), gettext("v prosinci"),
    )[index]


def _day(day: date, lang: str, year: bool = True) -> str:
    if lang == "cs":
        return formats.date_format(day, "j. E Y" if year else "j. E")
    return formats.date_format(day, "F j, Y" if year else "F j")


def _beers(number: int) -> str:
    return plural(number, gettext("%(n)s pivo"), gettext("%(n)s piva"), gettext("%(n)s piv")) % {"n": thousands(number)}


def _bars(values: list[int | None], labels: list[str], top: int | None, future_from: int | None = None) -> list[dict]:
    """Bars on one axis; a hidden number keeps a stub and says it has too few people."""

    peak = max((value for value in values if value), default=1)
    bars = []
    for index, (value, label) in enumerate(zip(values, labels, strict=True)):
        future = future_from is not None and index >= future_from
        height = max(value * 100 / peak, 3) if value and not future else 3
        bars.append({
            "label": label,
            "value": thousands(value) if value and not future else "",
            "height": f"{height:.1f}%",
            "top": f"{100 - height:.1f}%",
            "current": index == top,
            "future": future,
            "hidden": value is None and not future,
        })
    return bars


def tally(beers: int) -> dict:
    """Tally marks like the coaster on the app's first Pivní rok card, one mark for ``unit`` beers."""

    unit = next((unit for unit in _TALLY_UNITS if beers // unit <= _TALLY_MAX_MARKS), _TALLY_UNITS[-1])
    marks = beers // unit
    groups = -(-marks // 5)
    columns = max(1, min(groups, _TALLY_GROUPS_PER_ROW))
    jitter = random.Random(beers)
    path = []
    for group in range(groups):
        x0 = (group % columns) * _GROUP_WIDTH
        y0 = (group // columns) * _ROW_HEIGHT
        in_group = min(5, marks - group * 5)
        for stroke in range(min(4, in_group)):
            x = x0 + 8 + stroke * 8 + jitter.uniform(-1.2, 1.2)
            path.append(f"M{x:.1f} {y0 + 8 + jitter.uniform(-2, 2):.1f}L{x + jitter.uniform(-1.5, 1.5):.1f} {y0 + 52 + jitter.uniform(-2, 2):.1f}")
        if in_group == 5:
            path.append(f"M{x0 + 2:.1f} {y0 + 42 + jitter.uniform(-2, 2):.1f}L{x0 + 42:.1f} {y0 + 16 + jitter.uniform(-2, 2):.1f}")
    return {
        "unit": thousands(unit),
        "path": "".join(path),
        "width": columns * _GROUP_WIDTH,
        "height": -(-groups // columns) * _ROW_HEIGHT,
    }


def _summary(data: dict, lang: str) -> str:
    """The quotable sentences at the top: who, how much, when and the beer."""

    through = date.fromisoformat(data["through"])
    sentences = [
        with_times(
            gettext(
                "Od poloviny června, kdy appka začala piva počítat, do %(end)s zapsalo v Na pivo %(people)s lidí dohromady %(beers)s."
            ),
            end=time_tag(through, _day(through, lang)),
            people=thousands(data["people"]),
            beers=_beers(data["beers"]),
        ),
        gettext("Na pivo vyrazili %(evenings)skrát, piva padla %(pubs)s a průměrná výprava měla %(per_evening)s.") % {
            "evenings": thousands(data["evenings"]),
            "pubs": plural(data["pubs"], gettext("v %(n)s hospodě"), gettext("v %(n)s hospodách"), gettext("v %(n)s hospodách"))
            % {"n": thousands(data["pubs"])},
            "per_evening": gettext("%(n)s piva") % {"n": _per_evening(data["per_evening"])},
        },
    ]
    weekday, month = data["top_weekday"], data["top_month"]
    if weekday is not None and month is not None:
        sentences.append(
            gettext("Nejvíc výprav připadlo na %(weekday)s a nejvíc piv padlo %(month)s.") % {
                "weekday": _weekdays()[weekday][2], "month": _in_month(month),
            }
        )
    if beer := data["top_beer"]:
        sentences.append(
            gettext("Nejčastěji si lidi zapsali %(beer)s, %(count)s.") % {"beer": beer["name"], "count": _beers(beer["beers"])}
        )
    return mark_safe(" ".join(conditional_escape(sentence) for sentence in sentences))


def _per_evening(value: float) -> str:
    """3 or 2,8: a whole number without its zero, as people write it."""

    return thousands(int(value)) if value == int(value) else decimal(value)


def _partial_month(through: date, lang: str) -> str:
    """The month still running, which the chart shows only so far."""

    if (through + timedelta(days=1)).day == 1:
        return ""
    return gettext("%(month)s počítám jen do %(day)s.") % {
        "month": formats.date_format(through, "F").capitalize(), "day": _day(through, lang, year=False),
    }


def _best_day(best: dict | None, lang: str) -> dict | None:
    if not best:
        return None
    day = date.fromisoformat(best["day"])
    return {"label": time_tag(day, _day(day, lang)), "weekday": formats.date_format(day, "l"), "beers": _beers(best["beers"])}


def _prices(prices: dict | None, lang: str) -> dict | None:
    if not prices or not prices["last"]:
        return None
    last = date.fromisoformat(prices["last"]["day"])
    first = prices["first"]
    change = None
    if first:
        delta = prices["last"]["median"] - first["median"]
        since = time_tag(date.fromisoformat(first["day"]), _day(date.fromisoformat(first["day"]), lang))
        if delta > 0:
            change = with_times(gettext("o %(n)s Kč víc než %(since)s"), n=delta, since=since)
        elif delta < 0:
            change = with_times(gettext("o %(n)s Kč míň než %(since)s"), n=-delta, since=since)
        else:
            change = with_times(gettext("stejně jako %(since)s"), since=since)

    def city(area: dict) -> dict:
        return {**area, "label": place_name(area["name"]), "url": web_reverse("beer-prices-city", city=city_slug(area["name"]))}

    return {
        "median": prices["last"]["median"],
        "when": time_tag(last, _day(last, lang)),
        "change": change,
        "pubs": thousands(prices["last"]["pubs"]),
        "cheapest": [city(area) for area in prices["cheapest"]],
        "dearest": [city(area) for area in prices["dearest"]],
    }


def _share_card(stored: dict) -> dict:
    data = stored["data"]
    return {
        "kicker": gettext("Kolik piv lidi zapsali v Na pivo")
        if is_final(stored["computed_at"])
        else gettext("Průběžně: kolik piv lidi zapsali v Na pivo"),
        "title": gettext("Pivní rok %(year)s celého Česka") % {"year": YEAR},
        "hero": thousands(data["beers"]),
        "hero_label": plural(data["beers"], gettext("pivo"), gettext("piva"), gettext("piv")),
        "figures": [
            (thousands(data["people"]), gettext("lidí")),
            (thousands(data["evenings"]), gettext("výprav na pivo")),
            (thousands(data["pubs"]), gettext("hospod")),
        ],
        "address": settings.PUBLIC_WEB_ORIGIN.split("://", 1)[-1] + web_reverse("web-beer-year"),
    }


def _structured(data: dict, description: str, crumb_graph: dict, url: str, lang: str):
    return structured(crumb_graph, {
        "@type": "Dataset",
        "name": gettext("Pivní rok %(year)s celého Česka") % {"year": YEAR},
        "description": description,
        "url": url,
        "creator": AUTHOR,
        "publisher": organization_ref(settings.PUBLIC_WEB_ORIGIN),
        "dateModified": data["through"],
        "temporalCoverage": f"{YEAR}-06/{data['through']}",
        "spatialCoverage": {"@type": "Place", "name": gettext("Česko")},
        "isAccessibleForFree": True,
        "inLanguage": lang,
        "copyrightHolder": AUTHOR,
        "license": f"{settings.PUBLIC_WEB_ORIGIN}{DATA_LICENSE_PATH}",
        "variableMeasured": [
            {"@type": "PropertyValue", "name": gettext("Zapsaná piva"), "value": data["beers"]},
            {"@type": "PropertyValue", "name": gettext("Lidé, kteří zapsali aspoň jedno pivo"), "value": data["people"]},
            {"@type": "PropertyValue", "name": gettext("Výpravy na pivo (jeden člověk a jeden den)"), "value": data["evenings"]},
            {"@type": "PropertyValue", "name": gettext("Hospody se zapsaným pivem"), "value": data["pubs"]},
        ],
    })


@web_page
def beer_year(request: HttpRequest) -> HttpResponse:
    wait = throttle_wait(request, "web_pages")
    if wait:
        return too_many(request, wait, "beer-year")

    lang = request.web_lang
    stored = _stored()
    data = stored["data"] if stored else None
    title = gettext("Pivní rok %(year)s celého Česka") % {"year": YEAR}
    base = web_reverse("web-beer-year")
    crumbs, crumb_graph = breadcrumbs([("Na pivo", web_reverse("home")), (gettext("Pivní rok %(year)s") % {"year": YEAR}, base)])
    context: dict = {
        "crumbs": crumbs,
        "h1": title,
        "year": YEAR,
        "data": data,
        "quiet_download": True,
        "min_people": MIN_PEOPLE,
    }
    description = gettext(
        "Kolik piv lidi v Na pivo za rok %(year)s zapsali, kdy a kde se pilo nejvíc, co se nejčastěji pilo a za kolik."
    ) % {"year": YEAR}
    if data:
        through = date.fromisoformat(data["through"])
        computed = timezone.localtime(stored["computed_at"])
        weekdays = _weekdays()
        top_months = data["months"][: through.month]
        context.update({
            "summary": _summary(data, lang),
            "beers": thousands(data["beers"]),
            "beers_label": plural(data["beers"], gettext("pivo"), gettext("piva"), gettext("piv")),
            "tally": tally(data["beers"]),
            "figures": [
                {"value": thousands(data["people"]), "label": gettext("lidí zapsalo aspoň jedno pivo")},
                {"value": thousands(data["evenings"]), "label": gettext("výprav na pivo")},
                {"value": thousands(data["pubs"]), "label": gettext("hospod se zapsaným pivem")},
                {"value": _per_evening(data["per_evening"]), "label": gettext("piva na jednu výpravu")},
            ],
            "weekday_bars": _bars(data["weekdays"], [label for label, _, _ in weekdays], data["top_weekday"]),
            "top_weekday": weekdays[data["top_weekday"]][1] if data["top_weekday"] is not None else "",
            "month_bars": _bars(data["months"], [str(month) for month in _MONTHS], data["top_month"], through.month),
            "top_month": _in_month(data["top_month"]) if data["top_month"] is not None else "",
            "has_hidden_months": any(value is None for value in top_months),
            "partial_month": _partial_month(through, lang),
            "best_day": _best_day(data["best_day"], lang),
            "top_beers": [
                {**beer, "value": thousands(beer["beers"]),
                 "url": page_path(BeerPage.Kind.BEER, beer["key"], lang) if beer["page"] else ""}
                for beer in data["top_beers"]
            ],
            "cities": [
                {**city, "label": place_name(city["name"]), "value": thousands(city["beers"]),
                 "url": web_reverse("web-pubs-city", city=city["slug"])}
                for city in data["cities"]
            ],
            "pubs": [
                {**pub, "label": pub_name(pub["name"]), "place": place_name(pub["city"]), "value": thousands(pub["beers"]),
                 "url": pub_url(pub["name"], pub["key"])}
                for pub in data["top_pubs"]
            ],
            "prices": _prices(data["prices"], lang),
            "computed": time_tag(computed, formats.date_format(computed, "j. n. Y H:i" if lang == "cs" else "N j, Y, H:i")),
            "final": is_final(stored["computed_at"]),
            "final_day": time_tag(FINAL_AT.date(), _day(FINAL_AT.date(), lang)),
            "og_image": f"{settings.PUBLIC_WEB_ORIGIN}{web_reverse('beer-year-og')}?v={og_version(_share_card(stored))}",
            "structured_data": _structured(data, description, crumb_graph, f"{settings.PUBLIC_WEB_ORIGIN}{base}", lang),
        })
    else:
        context["structured_data"] = structured(crumb_graph)
    response = render_page(
        request,
        "web/public/beer_year.html",
        context,
        title=title,
        description=description,
        section="beer-year",
        indexable=bool(data),
        store_campaign=CAMPAIGN,
    )
    return public_cache(response)


@web_page
def beer_year_og(request: HttpRequest) -> HttpResponse:
    stored = _stored()
    return og_png(request, _share_card(stored) if stored and stored["data"] else None)


def sitemap_paths() -> list[str]:
    """The page once it shows a year; while it waits it is noindex."""

    return [web_reverse("web-beer-year", "cs")] if BeerYear.objects.filter(year=YEAR, data__isnull=False).exists() else []
