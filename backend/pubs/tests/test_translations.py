import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
PO = "locale/en/LC_MESSAGES/django.po"


def _entries(cwd: Path, flag: str) -> str:
    return subprocess.run(
        ["msgattrib", flag, "--no-wrap", PO], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.mark.skipif(shutil.which("xgettext") is None, reason="needs GNU gettext")
def test_every_server_string_has_an_english_translation(tmp_path):
    shutil.copytree(
        BACKEND / "pubs",
        tmp_path / "pubs",
        ignore=lambda _dir, names: [
            name for name in names if "." in name and not name.endswith((".py", ".html", ".txt"))
        ],
    )
    for name in ("config", "locale"):
        shutil.copytree(BACKEND / name, tmp_path / name)
    shutil.copy(BACKEND / "manage.py", tmp_path)

    subprocess.run(
        [sys.executable, "manage.py", "makemessages", "-l", "en", "--no-obsolete"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )

    assert _entries(tmp_path, "--untranslated") == "", f"Add the English msgstr to backend/{PO}."
    assert _entries(tmp_path, "--only-fuzzy") == "", f"Review the fuzzy msgstr in backend/{PO}."
