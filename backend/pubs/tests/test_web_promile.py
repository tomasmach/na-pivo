"""/promile: the blood alcohol calculator page. The numbers themselves are compared with the app in __tests__/promileWebParity.test.ts."""

from __future__ import annotations

import pytest
from django.core.cache import cache

from pubs.tests.sitemaps import sitemap_xml

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh_cache():
    cache.clear()
    yield
    cache.clear()


def test_the_calculator_page_is_indexable_in_both_languages(client):
    czech = client.get("/promile")
    english = client.get("/en/blood-alcohol-calculator")

    assert czech.status_code == english.status_code == 200
    html = czech.content.decode()
    assert '<link rel="canonical" href="https://na-pivo.cz/promile">' in html
    assert '<link rel="alternate" hreflang="en" href="https://na-pivo.cz/en/blood-alcohol-calculator">' in html
    assert "X-Robots-Tag" not in czech
    assert "Blood alcohol calculator" in english.content.decode()


def test_the_calculator_says_it_is_only_a_guess_and_never_that_you_may_drive(client):
    html = client.get("/promile").content.decode()

    assert "Je to jen orientační odhad. V Česku platí za volantem nulová tolerance, po pití neřiď." in html
    assert "můžeš řídit" not in html.lower()
    assert "ct=web-promile" in html and "utm_campaign%3Dpromile" in html


def test_the_calculator_is_in_the_sitemap_and_the_footer(client):
    sitemap = sitemap_xml(client)

    assert "<loc>https://na-pivo.cz/promile</loc>" in sitemap
    assert "<loc>https://na-pivo.cz/en/blood-alcohol-calculator</loc>" in sitemap
    assert client.get("/sitemap.xml").status_code == 200
    assert '<a href="/promile">Promile kalkulačka</a>' in client.get("/o-appce").content.decode()
