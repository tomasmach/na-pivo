"""The worker starts a new Django process for each of its jobs every five minutes."""

import os
import subprocess
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _packed_runs_after(code: str) -> int:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            f"{code}; from pubs.web.assets import packed_files; print(packed_files.cache_info().currsize)",
        ],
        cwd=BACKEND_ROOT,
        env={**os.environ, "DEBUG": "True", "DJANGO_SETTINGS_MODULE": "config.settings"},
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return int(result.stdout.split()[-1])


def test_only_the_web_process_packs_the_web_files():
    assert _packed_runs_after("import django; django.setup(); from django.core.management import call_command; call_command('check')") == 0
    assert _packed_runs_after("import config.asgi") == 1
