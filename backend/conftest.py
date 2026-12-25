import hashlib
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.core.files import locks
from django.db import connection

BACKEND_DIR = Path(__file__).resolve().parent
SCHEMA_TEMPLATE_DIR = Path.home() / ".cache" / "na-pivo" / "test-schema"
SCHEMA_TEMPLATE_MAX_AGE_S = 3 * 24 * 60 * 60

LOCALE_DIR = BACKEND_DIR / "locale"


def _compile_messages_if_stale() -> None:
    """Build the .mo catalogues when they are missing or older than their .po.

    The .mo files are gitignored (the Docker build compiles them), so a fresh
    checkout would otherwise run every English assertion against the Czech
    source string and pass for the wrong reason.
    """

    if not LOCALE_DIR.is_dir():
        return
    stale = False
    for po in LOCALE_DIR.rglob("*.po"):
        mo = po.with_suffix(".mo")
        if not mo.exists() or mo.stat().st_mtime < po.stat().st_mtime:
            stale = True
            break
    if not stale:
        return
    result = subprocess.run(
        [sys.executable, "manage.py", "compilemessages", "--ignore=.venv"],
        cwd=LOCALE_DIR.parent,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise pytest.UsageError(f"compilemessages failed:\n{result.stderr}")


_compile_messages_if_stale()


def _schema_template_path() -> Path:
    """Name the template after the migrations, the modules they import, the settings and the day.

    `pubs.models` is left out: migrations import it at load time, which also runs on a copy.
    """

    migrations = sorted(BACKEND_DIR.glob("*/migrations/*.py"))
    modules = {
        BACKEND_DIR.joinpath(*name.split("."))
        for migration in migrations
        for name in re.findall(r"^\s*(?:from|import) (pubs(?:\.\w+)+)", migration.read_text(), re.M)
        if name != "pubs.models" and not name.startswith("pubs.migrations")
    }
    helpers = {
        module / "__init__.py" if module.is_dir() else module.with_suffix(".py")
        for module in modules
    }
    inputs = [
        *migrations,
        *sorted(helpers),
        BACKEND_DIR / "config" / "settings.py",
        BACKEND_DIR / "uv.lock",
    ]
    digest = hashlib.sha256(
        f"{sys.version}|{sqlite3.sqlite_version}|{datetime.now(UTC).date()}".encode()
    )
    for path in inputs:
        content = path.read_bytes()
        digest.update(f"{path.relative_to(BACKEND_DIR)}:{len(content)}:".encode())
        digest.update(content)
    return SCHEMA_TEMPLATE_DIR / f"{digest.hexdigest()}.sqlite3"


def _drop_old_schema_templates() -> None:
    oldest = time.time() - SCHEMA_TEMPLATE_MAX_AGE_S
    for path in SCHEMA_TEMPLATE_DIR.iterdir():
        with suppress(FileNotFoundError):
            if path.stat().st_mtime < oldest:
                path.unlink()


@pytest.fixture(scope="session")
def django_db_setup(request, django_db_modify_db_settings, django_db_use_migrations):
    """Copy an already migrated SQLite database instead of replaying every migration.

    The first run with a given set of migrations migrates as usual and saves the result; parallel
    runs wait for it. Later runs start from the copy, and `migrate` still runs on top of it.
    """

    is_sqlite = connection.vendor == "sqlite"
    name = connection.creation._get_test_db_name() if is_sqlite else ""
    if not (is_sqlite and django_db_use_migrations) or not connection.creation.is_in_memory_db(name):
        request.getfixturevalue("django_db_setup")
        return

    template = _schema_template_path()
    with closing(sqlite3.connect(name, uri=True)) as database:
        if not template.exists():
            try:
                SCHEMA_TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
                lock = template.with_suffix(".lock").open("w")
            except OSError:
                request.getfixturevalue("django_db_setup")
                return
            with lock:
                locks.lock(lock, locks.LOCK_EX)
                if not template.exists():
                    request.getfixturevalue("django_db_setup")
                    unfinished = template.with_suffix(".unfinished")
                    unfinished.unlink(missing_ok=True)
                    with closing(sqlite3.connect(unfinished)) as target:
                        database.backup(target)
                    unfinished.replace(template)
                    _drop_old_schema_templates()
                    return
        with closing(sqlite3.connect(template)) as source:
            source.backup(database)
        request.getfixturevalue("django_db_setup")


@pytest.fixture(autouse=True)
def _send_friend_pushes_inside_the_test(settings):
    settings.FRIEND_PUSH_ASYNC = False


@pytest.fixture(autouse=True)
def _isolate_django_cache_between_tests():
    """Do not let request throttles or cached API rows leak across test cases."""

    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def _freeze_throttle_window(monkeypatch):
    """Keep each test's requests in one rate-limit window.

    SharedScopedRateThrottle counts per wall-clock window, so a burst that crosses
    a minute boundary on slow CI starts a fresh count and the expected 429 never comes.
    """
    from django.utils import timezone

    from pubs.api import throttling

    now = timezone.now()
    monkeypatch.setattr(throttling, "timezone", SimpleNamespace(now=lambda: now))
