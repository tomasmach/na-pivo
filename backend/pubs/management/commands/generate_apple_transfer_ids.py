"""
generate_apple_transfer_ids: run by the TRANSFERRING team before an app transfer.

Asks Apple for a transfer identifier of every Sign in with Apple user and stores it next
to the identity. Safe to interrupt and run again, finished identities are skipped.
The whole procedure is in docs/apple-team-transfer.md.

Usage:
    python manage.py generate_apple_transfer_ids --target-team ABCDE12345 --dry-run
    python manage.py generate_apple_transfer_ids --target-team ABCDE12345 --limit 1
    python manage.py generate_apple_transfer_ids --target-team ABCDE12345
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from pubs import apple_transfer
from pubs.management.apple_transfer_command import add_run_arguments, finish_run


class Command(BaseCommand):
    help = "Generate Apple transfer identifiers for another developer team."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--target-team", required=True, help="Team ID of the team that receives the app."
        )
        add_run_arguments(parser)

    def handle(self, *args, **options) -> None:
        target_team = options["target_team"]
        if not re.fullmatch(r"[A-Z0-9]{10}", target_team):
            raise CommandError("--target-team must be a 10-character Apple Team ID.")
        if target_team == settings.APPLE_TEAM_ID:
            raise CommandError(
                "--target-team is the team in APPLE_TEAM_ID. This command runs with the keys "
                "of the team that gives the app away."
            )

        def work(run: apple_transfer.TransferRun, api: apple_transfer.AppleMigrationApi) -> None:
            if options["dry_run"]:
                api.verify_keys(
                    apple_transfer.client_ids(
                        apple_transfer.identities_without_transfer_id(target_team)
                    )
                )
                return
            apple_transfer.generate_transfer_ids(
                run, api, target_team=target_team, limit=options["limit"]
            )

        def report() -> None:
            total = apple_transfer.identities_of_this_team().count()
            missing = apple_transfer.identities_without_transfer_id(target_team).count()
            self.stdout.write(f"Apple identities of this team: {total}")
            self.stdout.write(f"With a transfer identifier: {total - missing}")
            self.stdout.write(f"Missing: {missing}")

        finish_run(self, work, report, dry_run=options["dry_run"])
