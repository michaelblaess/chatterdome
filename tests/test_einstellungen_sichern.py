"""Die Einstellungsdatei darf nie stillschweigend durch Vorgaben ersetzt werden."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from chatterdome.kern.einstellungen import Einstellungen


@pytest.mark.parametrize("inhalt", [b'{"terminal": "wt",', '{"x": "Büro"}'.encode("cp1252"), b"[]"])
def test_unlesbare_datei_wird_vor_dem_schreiben_gesichert(tmp_path: Path, inhalt: bytes) -> None:
    datei = tmp_path / "einstellungen.json"
    datei.write_bytes(inhalt)
    einstellungen = Einstellungen(datei)
    einstellungen.laden()  # darf nicht werfen
    sicherung = einstellungen.speichern({"terminal": "cmd"})
    assert sicherung is not None and sicherung.read_bytes() == inhalt
    assert json.loads(datei.read_text(encoding="utf-8"))["terminal"] == "cmd"
    assert einstellungen.speichern({"terminal": "wt"}) is None


def test_abbruch_beim_schreiben_laesst_die_alte_datei_heil(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    datei = tmp_path / "einstellungen.json"
    einstellungen = Einstellungen(datei)
    einstellungen.speichern({"terminal": "wt"})
    vorher = datei.read_bytes()

    def scheitert(*_args: object) -> None:
        raise OSError("Platte voll")

    monkeypatch.setattr(os, "replace", scheitert)
    with pytest.raises(OSError, match="Platte voll"):
        einstellungen.speichern({"terminal": "cmd"})
    assert datei.read_bytes() == vorher
    assert [p.name for p in tmp_path.iterdir()] == [datei.name]
