"""Ein Programm im aktuellen Ordner darf nicht statt des echten starten (30.12.2026)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from chatterdome.kern import umgebung
from chatterdome.kern.lokale_quelle import _ohne_farbe

nur_windows = pytest.mark.skipif(sys.platform != "win32", reason="nur Windows sucht dort zuerst")

PROBE = """
import subprocess, sys
from chatterdome.kern import umgebung
if sys.argv[1] == "mit":
    umgebung.nur_aus_pfad()
print(subprocess.run(["git", "--version"], capture_output=True, text=True).stdout)
"""


@nur_windows
@pytest.mark.parametrize(("schutz", "echt"), [("ohne", False), ("mit", True)])
def test_git_kommt_aus_dem_pfad(tmp_path: Path, schutz: str, echt: bool) -> None:
    shutil.copy(Path(os.environ["SYSTEMROOT"]) / "System32" / "hostname.exe", tmp_path / "git.exe")
    lauf = subprocess.run(
        [sys.executable, "-c", PROBE, schutz], cwd=tmp_path, capture_output=True, text=True,
        env={k: w for k, w in os.environ.items() if k.upper() != umgebung.SUCHSPERRE}, check=True)
    assert lauf.stdout.startswith("git version") is echt


@nur_windows
def test_ein_neues_fenster_erbt_die_sperre_nicht(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(umgebung, "_sperre_von_uns", False)
    monkeypatch.delenv(umgebung.SUCHSPERRE, raising=False)
    umgebung.nur_aus_pfad()
    assert os.environ[umgebung.SUCHSPERRE] == "1"
    assert umgebung.SUCHSPERRE not in umgebung.ohne_suchsperre(dict(os.environ))
    monkeypatch.delenv(umgebung.SUCHSPERRE)


@nur_windows
def test_eine_eigene_einstellung_bleibt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(umgebung, "_sperre_von_uns", False)
    monkeypatch.setenv(umgebung.SUCHSPERRE, "1")
    umgebung.nur_aus_pfad()
    assert umgebung.SUCHSPERRE in umgebung.ohne_suchsperre(dict(os.environ))


def test_fehlermeldung_ohne_steuerzeichen() -> None:
    """OSC 52 in der Fehlerausgabe schriebe sonst in die Zwischenablage."""
    assert _ohne_farbe("\x1b[31mrot\x1b[0m \x1b]52;c;QUJD\x07ende") == "rot ]52;c;QUJDende"
