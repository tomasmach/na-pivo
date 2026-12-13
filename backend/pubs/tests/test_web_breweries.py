import uuid

import pytest
from django.test import Client
from django.urls import reverse
from rest_framework.test import APIClient

from pubs.api.tests.test_piva import _auth, _register
from pubs.beer_pages import save_beer_pages
from pubs.models import BreweryInterest, WebStatsDaily
from pubs.tests.sitemaps import sitemap_xml
from pubs.tests.test_web_public_pages import _menu

pytestmark = pytest.mark.django_db

CS = "/pro-pivovary"
EN = "/en/for-breweries"
DATA = {"brewery": "Pivovar Pod lesem", "name": "Jana", "email": "Jana@example.com"}


def test_brand_leads_to_a_cached_bilingual_sample_and_sitemap(client, django_assert_num_queries):
    api = APIClient()
    token, _ = _register(api, None)
    for i, price in enumerate([43, 51, 65, 53]):
        name, lat, lng = f"Hostinec U dubu {i}", 50.08 + i / 1000, 14.42
        added = api.post("/v1/pubs", {
            "client_id": str(uuid.uuid4()), "name": name, "lat": lat, "lng": lng, "location_source": "map_pin",
        }, format="json", **_auth(token))
        assert added.status_code == 201
        beers = [{"name": "Bernard 11°", "price_czk": price, "volume_ml": 500}]
        if i < 3:
            beers.append({"name": "Bernard 12°", "price_czk": 60, "volume_ml": 500})
        _menu(api, token, beers, name, lat, lng)
    save_beer_pages()

    cs = client.get(CS)
    with django_assert_num_queries(0):
        en = client.get(EN)
    assert cs.status_code == en.status_code == 200
    assert cs.context["sample"]["pubs"] == 4
    assert cs.context["sample"]["beer"]["median"] == 52
    assert cs.context["regions"] == [("Praha", 4)]
    assert en.context["regions"] == [("Prague", 4)]
    sitemap = sitemap_xml(client)
    for page, path, brand, privacy, title in (
        (cs, CS, "/pivo/znacka/bernard", "/ochrana-soukromi", "Pro pivovary"),
        (en, EN, "/en/beer/brand/bernard", "/en/privacy", "For breweries"),
    ):
        html = page.content.decode()
        assert title in html and "Bernard 11°" in html and "52 " in html
        assert 'property="og:description"' in html and f'href="{privacy}#report"' in html
        assert f'referrerpolicy="origin" href="{path}"' in client.get(brand).content.decode()
        assert f"{path}</loc>" in sitemap


def test_only_new_contacts_count_and_duplicates_do_not_overwrite(admin_client):
    client = Client(enforce_csrf_checks=True)
    page = client.get(EN)
    assert "/web/stats.js" in page.content.decode()
    assert client.post(EN, DATA).status_code == 403
    client.post("/web/stats", {"type": "view", "path": EN}, content_type="application/json",
                HTTP_USER_AGENT="Mozilla/5.0 (iPhone) Safari/605.1.15")
    csrf = client.cookies["csrftoken"].value
    sent = client.post(EN, {**DATA, "note": "Zajímají mě kraje."}, HTTP_X_CSRFTOKEN=csrf)
    repeated = client.post(CS, {**DATA, "email": " jana@EXAMPLE.com ", "name": "Eva"}, HTTP_X_CSRFTOKEN=csrf)
    assert sent.status_code == repeated.status_code == 200
    assert sent.context["sent"] and repeated.context["sent"]
    assert "/web/stats.js" not in sent.content.decode()
    contact = BreweryInterest.objects.get()
    assert (contact.brewery, contact.name, contact.email, contact.note) == (
        DATA["brewery"], "Jana", "jana@example.com", "Zajímají mě kraje."
    )
    assert set(WebStatsDaily.objects.values_list("page", "metric", "lang", "count")) == {
        ("web-breweries", "view", "en", 1), ("web-breweries", "brewery_interest", "en", 1)
    }
    assert contact.email in admin_client.get(reverse("admin:pubs_breweryinterest_changelist")).content.decode()
    report = admin_client.get(reverse("admin:pubs_webstatsdaily_changelist")).content.decode()
    assert "Noví zájemci o report čepu (1)" in report and contact.email not in report


def test_honeypot_and_invalid_data_never_store_contacts(client):
    assert client.post(CS, {**DATA, "website": "spam"}).context["sent"]
    invalid = client.post(CS, {**DATA, "email": "broken"})
    assert invalid.status_code == 400
    assert 'aria-invalid="true"' in invalid.content.decode() and DATA["brewery"] in invalid.content.decode()
    assert not BreweryInterest.objects.exists()
    assert not WebStatsDaily.objects.exists()


def test_both_languages_share_a_limit_per_address(client):
    for i in range(5):
        assert client.post(CS, {**DATA, "email": f"lead{i}@example.com"}).status_code == 200
    limited = client.post(EN, DATA)
    assert limited.status_code == 429 and int(limited["Retry-After"]) > 0
    assert DATA["brewery"] in limited.content.decode()
    assert BreweryInterest.objects.count() == 5
    assert client.post(EN, DATA, REMOTE_ADDR="192.0.2.1").status_code == 200
    assert BreweryInterest.objects.get(email="jana@example.com").note == ""
