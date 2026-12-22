"""
exchange_apple_transfer_ids: run by the RECIPIENT team after an app transfer.

Exchanges stored transfer identifiers for subjects of the team in APPLE_TEAM_ID, so
people keep signing in to their original account. Works for 60 days after the transfer.
Safe to interrupt and run again, finished identities are skipped.
The whole procedure is in docs/apple-team-transfer.md.

Usage:
    python manage.py exchange_apple_transfer_ids --dry-run
    python manage.py exchange_apple_transfer_ids --limit 1
    python manage.py exchange_apple_transfer_ids
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from pubs import apple_transfer
from pubs.management.apple_transfer_command import add_run_arguments, finish_run


class Command(BaseCommand):
    help = "Exchange Apple transfer identifiers for subjects of the team in APPLE_TEAM_ID."

    def add_arguments(self, parser) -> None:
        add_run_arguments(parser)

    def handle(self, *args, **options) -> None:
        if not settings.APPLE_TEAM_ID:
            raise CommandError("APPLE_TEAM_ID is not configured.")

        def work(run: apple_transfer.TransferRun, api: apple_transfer.AppleMigrationApi) -> None:
            if options["dry_run"]:
                api.verify_keys(apple_transfer.client_ids(apple_transfer.identities_to_exchange()))
                return
            apple_transfer.exchange_transfer_ids(run, api, limit=options["limit"])

        def report() -> None:
            total = apple_transfer.apple_identities().count()
            waiting = apple_transfer.identities_to_exchange().count()
            stuck = apple_transfer.identities_stuck_with_other_team().count()
            self.stdout.write(f"Apple identities: {total}")
            self.stdout.write(f"Belong to this team: {total - waiting - stuck}")
            self.stdout.write(f"Waiting for exchange: {waiting}")
            self.stdout.write(f"Without a transfer identifier for this team: {stuck}")

        finish_run(self, work, report, dry_run=options["dry_run"])
