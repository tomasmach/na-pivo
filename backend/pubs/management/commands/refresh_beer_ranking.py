"""Rebuild the beer and pub rankings. The worker runs it every tick; each works at most once an hour."""

from django.core.management.base import BaseCommand

from pubs.beer_ranking import refresh_beer_ranking
from pubs.pub_ranking import refresh_pub_ranking


class Command(BaseCommand):
    help = "Rebuild the national beer ranking, the global numbers of beer pages and the pub ranking."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--force", action="store_true", help="Rebuild even when the ranking is fresh."
        )

    def handle(self, *args, **options) -> None:
        for label, refresh in (("beer", refresh_beer_ranking), ("pub", refresh_pub_ranking)):
            ranked = refresh(force=options["force"])
            if ranked is None:
                self.stdout.write(f"{label} ranking: fresh")
            else:
                self.stdout.write(f"{label} ranking: ranked={ranked}")
