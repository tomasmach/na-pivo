"""What generate_apple_transfer_ids and exchange_apple_transfer_ids have in common."""

from __future__ import annotations

from argparse import ArgumentParser, ArgumentTypeError
from collections.abc import Callable

from django.core.management.base import BaseCommand, CommandError

from pubs.apple_transfer import AppleMigrationApi, AppleTransferAbortedError, TransferRun


def _positive_int(raw: str) -> int:
    if not raw.isdecimal() or int(raw) < 1:
        raise ArgumentTypeError("must be a positive number")
    return int(raw)


def add_run_arguments(parser: ArgumentParser) -> None:
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check the team keys with Apple and print counts. Sends no user and writes nothing.",
    )
    parser.add_argument(
        "--limit", type=_positive_int, default=None, help="Process at most this many identities."
    )


def finish_run(
    command: BaseCommand,
    work: Callable[[TransferRun, AppleMigrationApi], None],
    report: Callable[[], None],
    *,
    dry_run: bool,
) -> None:
    run = TransferRun()
    stopped_by = ""
    try:
        work(run, AppleMigrationApi())
    except AppleTransferAbortedError as exc:
        stopped_by = str(exc)
    except KeyboardInterrupt:
        stopped_by = "Interrupted. Run the same command again to continue."

    for account_id, code in run.failed_accounts:
        command.stdout.write(f"  account {account_id}: {code}")
    if dry_run:
        command.stdout.write("Dry run, nothing was written.")
    else:
        command.stdout.write(f"Done in this run: {run.done}")
        command.stdout.write(f"Failed in this run: {run.errors.total()}")
        for code, count in run.errors.most_common():
            command.stdout.write(f"  {code}: {count}")
    report()
    if stopped_by:
        raise CommandError(stopped_by)
