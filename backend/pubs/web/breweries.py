from collections import Counter

from django import forms
from django.core.cache import cache
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from pubs import pub_reach, web_stats
from pubs.accounts import normalize_email
from pubs.beer_pages import MIN_PUBS, counted
from pubs.models import BeerPage, BreweryInterest, WebStatsDaily
from pubs.price_map import FRESH_DAYS
from pubs.regions import region_of
from pubs.web.pages import render_page, web_page
from pubs.web.public_common import PAGE_CACHE_SECONDS, region_names, throttle_wait
from pubs.web.routes import web_reverse


def _sample() -> dict:
    brand = BeerPage.objects.filter(kind=BeerPage.Kind.BRAND, key="bernard").first()
    if not brand:
        return {}

    beers = brand.data["beers"]
    pages = BeerPage.objects.filter(
        kind=BeerPage.Kind.BEER, day=brand.day, key__in=[beer["key"] for beer in beers]
    ).values_list("data", flat=True)
    pubs = {
        pub.get("cache_key") or (pub["name"], pub["lat"], pub["lng"]): pub
        for page in pages
        for pub in page["listed"]
        if pub["fresh"]
    }
    regions = Counter(code for pub in pubs.values() if (code := region_of(pub["lat"], pub["lng"])))
    return {
        "day": brand.day,
        "brand": brand.data["name"],
        "pubs": brand.data["pubs"],
        "beer": next((beer for beer in beers if beer["median"] is not None), beers[0]),
        "regions": regions.most_common(3),
    }


class BreweryForm(forms.Form):
    brewery = forms.CharField(max_length=150)
    name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)
    note = forms.CharField(max_length=1000, required=False)

    @transaction.atomic
    def save(self, request: HttpRequest) -> None:
        email = normalize_email(self.cleaned_data["email"])
        _, created = BreweryInterest.objects.get_or_create(
            email=email, defaults={key: self.cleaned_data[key] for key in ("brewery", "name", "note")}
        )
        if created:
            web_stats.record(web_stats.Hit(
                day=pub_reach.reach_day(timezone.now()),
                page="web-breweries",
                path="",
                lang=request.web_lang,
                metric=WebStatsDaily.Metric.BREWERY_INTEREST,
                source="internal",
                referrer="",
                campaign="",
                device=web_stats.device_of(request.headers.get("User-Agent", "")),
            ))


@web_page
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def breweries(request: HttpRequest) -> HttpResponse:
    form = BreweryForm(request.POST if request.method == "POST" else None)
    sent = False
    wait = None
    status = 200
    if form.is_bound:
        if request.POST.get("website"):
            sent = True
        elif wait := throttle_wait(request, "brewery_interest"):
            status = 429
        elif form.is_valid():
            form.save(request)
            sent = True
        else:
            status = 400

    sample = cache.get_or_set("web:brewery-sample", _sample, PAGE_CACHE_SECONDS)
    names = region_names()
    units = (gettext("hospoda"), gettext("hospody"), gettext("hospod"))
    response = render_page(
        request,
        "web/public/breweries.html",
        {
            "crumbs": [{"label": "Na pivo", "url": web_reverse("home")}, {"label": gettext("Pro pivovary")}],
            "sample": sample,
            "fresh_days": FRESH_DAYS,
            "min_pubs": MIN_PUBS,
            "brand_pubs": counted(sample["pubs"], *units) if sample else "",
            "beer_pubs": counted(sample["beer"]["pubs"], *units) if sample else "",
            "quiet_download": True,
            "regions": [(names[code][1], count) for code, count in sample.get("regions", [])],
            "form": form,
            "sent": sent,
            "skip_stats": form.is_bound,
            "wait": wait,
        },
        title=gettext("Měsíční report čepu pro pivovary"),
        description=gettext(
            "Kde čepují vaše pivo, kde přibylo nebo zmizelo a kolik stojí půllitr v jednotlivých krajích. Podívejte se na ukázku z dat Na pivo."
        ),
        status=status,
        indexable=not form.is_bound,
    )
    if wait:
        response["Retry-After"] = str(wait)
    return response


def sitemap_paths() -> list[str]:
    return [web_reverse("web-breweries", "cs")]
