"""Store everyone's Pivní rok behind /pivni-rok-2026. The worker runs it every tick; it works at most every 3 hours,
and once the year is over just once more, a day after the end."""

from django.core.management.base import BaseCommand

from pubs.beer_year import refresh_beer_year


class Command(BaseCommand):
    help = "Rebuild the totals of the public Pivní rok page."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--force", action="store_true", help="Rebuild even when the totals are fresh or final; final ones may then show what deleted accounts took away.")

    def handle(self, *args, **options) -> None:
        stored = refresh_beer_year(force=options["force"])
        self.stdout.write("beer year: stored" if stored else "beer year: fresh")
