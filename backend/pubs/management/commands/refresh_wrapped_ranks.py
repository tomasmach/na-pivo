"""Rebuild everyone's Pivní rok spreads. The worker runs it every tick; it works at most once an hour."""

from django.core.management.base import BaseCommand

from pubs.api.wrapped import refresh_wrapped_ranks


class Command(BaseCommand):
    help = "Rebuild the spreads behind the Pivní rok shares (top X % of N people)."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--force", action="store_true", help="Rebuild even when the spreads are fresh.")

    def handle(self, *args, **options) -> None:
        stored = refresh_wrapped_ranks(force=options["force"])
        self.stdout.write("wrapped ranks: fresh" if stored is None else f"wrapped ranks: stored={stored}")
