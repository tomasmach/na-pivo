"""/pivni-rok-2026: everyone's year of beers, counted like the app's own Pivní rok and never pointing at one person.

Drinks go through POST /v1/drinks with the server clock a minute after the drink, as when the phone was online.
"""

from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from pubs import beer_year
from pubs.beer_year import build_beer_year, refresh_beer_year
from pubs.models import BeerYear, PubDirectory
from pubs.tests.sitemaps import sitemap_xml

PRAGUE = ZoneInfo("Europe/Prague")
URL = "/pivni-rok-2026"


@pytest.fixture(autouse=True)
def _small_thresholds(monkeypatch, settings):
    monkeypatch.setattr(beer_year, "MIN_PEOPLE", 3)
    monkeypatch.setattr(beer_year, "YEAR_MIN_PEOPLE", 4)
    settings.REST_FRAMEWORK = {
        **settings.REST_FRAMEWORK,
        "DEFAULT_THROTTLE_RATES": {
            **settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
            "account": "10000/min",
            "drinks": "10000/min",
        },
    }


def _at(day: str, hour: int = 20, minute: int = 0) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}:00").replace(tzinfo=PRAGUE)


def _pub(name: str, lat: float, lng: float, city: str) -> dict:
    PubDirectory.objects.create(
        name=name, lat=lat, lng=lng, city=city, country="CZ", source="test", refreshed_at=timezone.now()
    )
    return {"name": name, "lat": lat, "lng": lng, "city": city}


class People:
    def __init__(self) -> None:
        self.client = APIClient()

    def join(self) -> str:
        resp = self.client.post("/v1/account", data={"device_id": str(uuid.uuid4())}, format="json")
        assert resp.status_code == 201, resp.content
        return resp.json()["token"]

    def beer(self, token: str, at: datetime, pub: dict | None = None, name: str = "Pilsner Urquell", posted: datetime | None = None):
        payload = {
            "client_id": str(uuid.uuid4()),
            "drink_type": "beer",
            "beer": {"name": name, "volume_ml": 500},
            "drank_at": at.isoformat(),
            **(pub or {"place_context": "private"}),
        }
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(timezone, "now", lambda: posted or at + timedelta(minutes=1))
            resp = self.client.post("/v1/drinks", data=payload, format="json", HTTP_AUTHORIZATION=f"Bearer {token}")
        assert resp.status_code in (200, 201), resp.content


@pytest.fixture
def people():
    return People()


def _friday_crowd(people: People, pub: dict, count: int = 4) -> list[str]:
    """``count`` people, each with two beers at ``pub`` on Friday 2 October and one at home on Saturday 3 October."""

    tokens = []
    for _ in range(count):
        token = people.join()
        people.beer(token, _at("2026-10-02", 19), pub)
        people.beer(token, _at("2026-10-02", 20), pub, name="Kozel 11°")
        people.beer(token, _at("2026-10-03", 18))
        tokens.append(token)
    return tokens


@pytest.mark.django_db
def test_year_counts_the_drinking_day_like_the_personal_recap(people):
    lokal = _pub("Lokál Dlouhá", 50.09, 14.42, "Praha 1")
    tokens = _friday_crowd(people, lokal, count=6)
    for token in tokens[:3]:
        people.beer(token, _at("2027-01-01", 2), lokal)
    people.beer(tokens[0], _at("2026-01-01", 3), lokal)
    people.beer(tokens[1], _at("2026-06-01"), lokal, posted=_at("2026-09-01"))
    gone = people.join()
    people.beer(gone, _at("2026-10-02", 21), lokal)
    assert people.client.delete("/v1/account/me", HTTP_AUTHORIZATION=f"Bearer {gone}").status_code == 204

    year = build_beer_year(now=_at("2026-12-16", 10))

    assert year["people"] == 6
    assert year["beers"] == 6 * 3 + 3
    assert year["evenings"] == 6 * 2 + 3
    assert year["pubs"] == 1
    assert year["per_evening"] == 1.4
    assert year["through"] == "2026-12-16"
    assert year["weekdays"][3:6] == [3, 6, 6]
    assert year["top_weekday"] == 4
    assert year["months"][9] == 18
    assert year["months"][11] == 3
    assert year["top_month"] == 9
    assert year["best_day"] == {"day": "2026-10-02", "beers": 12}


@pytest.mark.django_db
def test_a_beer_pub_or_city_shows_only_with_enough_people_and_nobody_dominating(people):
    lokal = _pub("Lokál Dlouhá", 50.09, 14.42, "Praha 1")
    tygr = _pub("U Zlatého tygra", 50.09, 14.42, "Praha 1")
    cap = _pub("U Čápa", 49.19, 16.6, "Brno")
    regular = _pub("Hospoda Na Rohu", 49.83, 18.29, "Ostrava")
    tokens = _friday_crowd(people, lokal, count=6)
    for token in tokens[:2]:
        people.beer(token, _at("2026-11-27"), tygr)
    for token in tokens[:2]:
        people.beer(token, _at("2026-11-06"), cap, name="Svijanský Máz 11°")
    for minutes in (0, 20, 40):
        people.beer(tokens[2], _at("2026-11-13", 18) + timedelta(minutes=minutes), regular)
    for token in tokens[3:5]:
        people.beer(token, _at("2026-11-13", 18), regular)
    for token in tokens[4:6]:
        people.beer(token, _at("2026-11-14"), name="Domácí ležák")

    year = build_beer_year(now=_at("2026-12-16", 10))

    assert [(beer["name"], beer["beers"]) for beer in year["top_beers"]] == [
        ("Pilsner Urquell", 19), ("Velkopopovický Kozel 11°", 6),
    ]
    assert year["top_beer"]["name"] == "Pilsner Urquell"
    assert [(pub["name"], pub["city"], pub["beers"]) for pub in year["top_pubs"]] == [("Lokál Dlouhá", "Praha", 12)]
    assert year["cities"] == []
    stored = json.dumps(year, ensure_ascii=False)
    for hidden in ("Svijan", "Čáp", "Brno", "Rohu", "Ostrava", "tygr", "Domácí"):
        assert hidden not in stored


def test_a_hidden_month_takes_the_smallest_shown_one_along_so_the_year_total_cannot_give_it_away():
    months = [Counter() for _ in range(12)]
    months[2] = Counter({1: 1})
    months[9] = Counter({2: 1, 3: 1, 4: 1})
    months[10] = Counter({5: 2, 6: 2, 7: 2})

    values = beer_year._chart(months)

    assert values == [None] * 10 + [6, None]
    assert beer_year._leader(months, values) == 10


def test_the_best_day_stays_hidden_when_its_month_is_hidden():
    days = [(person, date(2026, 1, 10), 1) for person in range(6)] + [(6, date(2026, 1, 20), 1)]
    days += [(10 + person, date(2026, 2, 6 + person % 2), 1) for person in range(9)]
    days += [(20, date(2026, 3, 5), 1)]

    when = beer_year._when(days)

    assert when["months"][:3] == [None, 9, None]
    assert when["best_day"] is None


@pytest.mark.django_db
def test_a_pub_outside_the_shown_cities_hides_when_the_year_would_give_its_neighbour_away(people):
    for index in range(3):
        people.beer(people.join(), _at("2026-10-02"), _pub(f"Praha {index}", 50.08 + index / 100, 14.42, "Praha 2"))
    brno = _pub("U Čápa", 49.19, 16.6, "Brno")
    for _ in range(3):
        people.beer(people.join(), _at("2026-10-02"), brno)
    people.beer(people.join(), _at("2026-10-02"), _pub("Pod Špilberkem", 49.2, 16.6, "Brno"))

    year = build_beer_year(now=_at("2026-12-16", 10))

    assert [(city["name"], city["beers"]) for city in year["cities"]] == [("Praha", 3)]
    assert year["top_pubs"] == []


@pytest.mark.django_db
def test_too_few_people_store_no_year_and_the_page_waits(client, people):
    _friday_crowd(people, _pub("Lokál Dlouhá", 50.09, 14.42, "Praha 1"), count=3)

    assert refresh_beer_year(now=_at("2026-12-16", 10)) is True
    assert BeerYear.objects.get(year=2026).data is None
    response = client.get(URL)

    assert response.status_code == 200
    assert "Pivní rok se ještě počítá" in response.content.decode()
    assert response["X-Robots-Tag"] == "noindex, nofollow"


@pytest.mark.django_db
def test_refresh_runs_at_most_every_three_hours():
    now = _at("2026-12-16", 10)

    assert refresh_beer_year(now=now) is True
    assert refresh_beer_year(now=now + timedelta(hours=2)) is False
    assert refresh_beer_year(now=now + timedelta(hours=3, minutes=1)) is True


@pytest.mark.django_db
def test_once_the_year_is_over_the_last_stored_year_stays_even_when_someone_leaves(client, people):
    tokens = _friday_crowd(people, _pub("Lokál Dlouhá", 50.09, 14.42, "Praha 1"))
    assert refresh_beer_year(now=_at("2026-12-31", 23)) is True
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(timezone, "now", lambda: _at("2027-01-01", 4, 2))
        assert people.client.delete("/v1/account/me", HTTP_AUTHORIZATION=f"Bearer {tokens[0]}").status_code == 204

    assert refresh_beer_year(now=_at("2027-01-01", 4, 5)) is False
    assert refresh_beer_year(now=_at("2027-03-01")) is False
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(timezone, "now", lambda: _at("2027-01-02", 12))
        text = re.sub(r"<[^>]+>", "", client.get(URL).content.decode())
    assert "Od poloviny června, kdy appka začala piva počítat, do 31. prosince 2026 zapsalo v Na pivo 4 lidí dohromady 12 piv." in text
    assert "Rok skončil. Čísla jsem spočítal naposledy 31. 12. 2026 23:00 a už se nemění." in text


@pytest.mark.django_db
def test_page_reads_the_stored_year_and_never_the_drinks(client, people):
    _friday_crowd(people, _pub("Lokál Dlouhá", 50.09, 14.42, "Praha 1"))
    refresh_beer_year(now=_at("2026-12-16", 10))

    with CaptureQueriesContext(connection) as first:
        assert client.get(URL).status_code == 200
    with CaptureQueriesContext(connection) as warm:
        assert client.get(URL).status_code == 200

    assert not [query for query in first.captured_queries if "pubs_drinklog" in query["sql"]]
    assert [query["sql"] for query in warm.captured_queries if "pubs_apiratelimitbucket" not in query["sql"]] == []


@pytest.mark.django_db
def test_page_quotes_the_year_and_sends_store_taps_to_its_campaign(client, people):
    _friday_crowd(people, _pub("Lokál Dlouhá", 50.09, 14.42, "Praha 1"))
    refresh_beer_year(now=_at("2026-12-16", 10))

    html = client.get(URL).content.decode()
    summary = re.search(r'<p class="by-head__summary">(.*?)</p>', html, re.S).group(1)
    text = re.sub(r"<[^>]+>", "", summary)

    assert "Od poloviny června, kdy appka začala piva počítat, do 16. prosince 2026 zapsalo v Na pivo 4 lidí dohromady 12 piv." in text
    assert "Na pivo vyrazili 8krát, piva padla v 1 hospodě a průměrná výprava měla 1,5 piva." in text
    assert "Nejvíc výprav připadlo na pátek a nejvíc piv padlo v říjnu." in text
    assert "Nejčastěji si lidi zapsali Pilsner Urquell, 8 piv." in text
    assert '<time datetime="2026-12-16">' in summary
    assert "<title>Pivní rok 2026 celého Česka | Na pivo</title>" in html
    assert 'href="https://apps.apple.com/cz/app/id6773790025?ct=web-beer-year-cz&amp;mt=8"' in html
    assert "utm_campaign%3Dbeer-year-cz" in html
    assert re.search(r'<meta property="og:image" content="https://na-pivo.cz/pivni-rok-2026/og.png\?v=\w+">', html)
    graph = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))["@graph"]
    dataset = next(node for node in graph if node["@type"] == "Dataset")
    assert dataset["temporalCoverage"] == "2026-06/2026-12-16"
    assert {item["name"]: item["value"] for item in dataset["variableMeasured"]}["Zapsaná piva"] == 12

    image = client.get("/pivni-rok-2026/og.png")
    assert image.status_code == 200 and image["Content-Type"] == "image/png"


@pytest.mark.django_db
def test_english_page_and_links_from_prices_news_and_the_sitemap(client, people):
    _friday_crowd(people, _pub("Lokál Dlouhá", 50.09, 14.42, "Praha 1"))
    refresh_beer_year(now=_at("2026-12-16", 10))

    english = client.get("/en/beer-year-2026").content.decode()
    assert "<title>Czechia&#x27;s beer year 2026 | Na pivo</title>" in english
    assert "From mid-June, when the app started counting beers, to December 16, 2026, 4 people logged 12 beers in Na pivo." in re.sub(r"<[^>]+>", "", english)
    assert 'href="/pivni-rok-2026"' in client.get("/ceny").content.decode()
    assert 'href="/pivni-rok-2026"' in client.get("/novinky").content.decode()
    xml = sitemap_xml(client)
    assert "<loc>https://na-pivo.cz/pivni-rok-2026</loc>" in xml
    assert '<xhtml:link rel="alternate" hreflang="en" href="https://na-pivo.cz/en/beer-year-2026"/>' in xml
