"""/promile: a blood alcohol calculator that counts in the browser with the app's model (``promile.js``)."""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.utils.translation import gettext

from pubs.web.pages import render_page, web_page
from pubs.web.public_common import breadcrumbs, decimal, home_og_image, public_cache, structured
from pubs.web.routes import web_reverse

CAMPAIGN = "promile"
ETHANOL_DENSITY = 0.789
SOURCE_URL = "https://de.wikipedia.org/wiki/Blutalkoholkonzentration"
LAW_URL = "https://www.zakonyprolidi.cz/cs/2000-361#p5-2"


def _drinks() -> list[dict]:
    rows = [
        ("beer10", gettext("Pivo 10°"), gettext("0,5 l"), 500, 4.2, 0),
        ("beer12", gettext("Pivo 12°"), gettext("0,5 l"), 500, 5.0, 2),
        ("wine", gettext("Víno"), gettext("2 dl"), 200, 12.0, 0),
        ("shot", gettext("Panák"), gettext("4 cl"), 40, 40.0, 0),
    ]
    drinks = []
    for name, label, volume, ml, abv, value in rows:
        percent = decimal(abv) if abv % 1 else str(int(abv))
        drinks.append({
            "name": name,
            "label": label,
            "volume": volume,
            "size": gettext("%(volume)s, %(abv)s %%") % {"volume": volume, "abv": percent},
            "abv": f"{percent} %",
            "grams": gettext("%(grams)s g") % {"grams": decimal(ml * abv / 100 * ETHANOL_DENSITY)},
            "value": value,
            "less": gettext("Ubrat: %(drink)s") % {"drink": label},
            "more": gettext("Přidat: %(drink)s") % {"drink": label},
        })
    return drinks


def _sexes() -> list[dict]:
    return [
        {"value": "male", "label": gettext("Muž"), "checked": True},
        {"value": "female", "label": gettext("Žena"), "checked": False},
    ]


def _body() -> list[dict]:
    return [
        {"name": "weightKg", "label": gettext("Váha"), "unit": "kg", "min": 40, "max": 200, "value": 80,
         "error": gettext("Váha od 40 do 200 kg.")},
        {"name": "heightCm", "label": gettext("Výška"), "unit": "cm", "min": 140, "max": 220, "value": 180,
         "error": gettext("Výška od 140 do 220 cm.")},
        {"name": "age", "label": gettext("Věk"), "unit": gettext("let"), "min": 18, "max": 99, "value": 30,
         "error": gettext("Věk od 18 do 99 let.")},
    ]


def _text() -> dict[str, str]:
    """Sentences the script fills with numbers and times."""

    return {
        "range": gettext("Spíš {low} až {high} ‰."),
        "upTo": gettext("Může to být až {high} ‰."),
        "rising": gettext("Stoupne až na {promile} ‰ kolem {time}"),
        "zero": gettext("Na nule {when}"),
        "mini": gettext("Odhad teď {promile} ‰, na nule {when}"),
        "atZero": gettext("Podle odhadu jsi na nule."),
        "empty": gettext("Přidej aspoň jedno pití."),
        "invalid": gettext("Oprav zvýrazněné údaje."),
        "today": gettext("dnes kolem {time}"),
        "tomorrow": gettext("zítra kolem {time}"),
        "onDate": gettext("{date} kolem {time}"),
    }


@web_page
def promile(request: HttpRequest) -> HttpResponse:
    title = gettext("Promile kalkulačka: kolik máš promile a kdy budeš na nule")
    description = gettext(
        "Spočítej si odhad promile po pivu, víně nebo panáku a kdy budeš na nule. Stejný výpočet jako v appce "
        "Na pivo, jen orientační. Za volantem platí nula."
    )
    crumbs, crumb_graph = breadcrumbs([("Na pivo", web_reverse("home")), (gettext("Promile kalkulačka"), web_reverse("web-promile"))])
    response = render_page(
        request,
        "web/public/promile.html",
        {
            "crumbs": crumbs,
            "sexes": _sexes(),
            "body": _body(),
            "drinks": _drinks(),
            "text": _text(),
            "zero": decimal(0),
            "source_url": SOURCE_URL,
            "law_url": LAW_URL,
            "quiet_download": True,
            "og_image_url": home_og_image(),
            "og_image_alt": gettext("Pivní deníček Na pivo: piva za život, kalendář večerů a mapa hospod."),
            "structured_data": structured(crumb_graph),
        },
        title=title,
        description=description,
        section="promile",
        store_campaign=CAMPAIGN,
    )
    return public_cache(response, 3600)


def sitemap_paths() -> list[str]:
    return [web_reverse("web-promile", "cs")]
