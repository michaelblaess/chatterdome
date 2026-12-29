"""Ordnernamen, Transkripte und Nachrichten sind Fremdtext und loesen nichts aus."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from chatterdome.kern import terminals
from chatterdome.kern.lokale_quelle import LokaleQuelle
from chatterdome.kern.terminals import Terminal, startdatei
from chatterdome.kern.transkripte import alle_quellen
from chatterdome.tui.schutz import klartext
from chatterdome.tui.starter import _zeile
from chatterdome.tui.widgets.such_panel import SuchPanel

ESC = "a\x1b]52;c;QUJD\x07b\x9b2J"


def _zelle(text: str):  # type: ignore[no-untyped-def]
    return SuchPanel._fundzelle(SuchPanel.__new__(SuchPanel), text)


def test_treffer_hat_nur_die_hervorhebung() -> None:
    zelle = _zelle("a [@click=app.quit]KLICK[/] [/x] [b]treffer[/b] ende")
    assert zelle.plain == "a [@click=app.quit]KLICK[/] [/x] treffer ende"
    assert [str(spanne.style) for spanne in zelle.spans] == ["bold"]
    assert zelle.plain[zelle.spans[0].start : zelle.spans[0].end] == "treffer"
    assert (zelle.no_wrap, zelle.overflow) == (True, "ellipsis")


def test_steuerzeichen_kommen_nicht_ans_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _zelle(ESC).plain == "a]52;c;QUJDb2J"
    assert klartext(ESC + "\n\tc") == "a]52;c;QUJDb2J\n\tc"

    quelle = LokaleQuelle()
    antwort = SimpleNamespace(stdout=json.dumps({"instanzen": [{"aufgabe": ESC, "pid": 1}]}))
    monkeypatch.setattr(quelle, "_lauf", lambda *a, **k: (antwort, ""))
    assert quelle._json([])[0] == {"instanzen": [{"aufgabe": "a]52;c;QUJDb2J", "pid": 1}]}

    ordner = tmp_path / "projekt"
    ordner.mkdir()
    satz = {
        "type": "user",
        "timestamp": "2026-12-29T10:00:00Z",
        "message": {"role": "user", "content": ESC},
    }
    (ordner / "s.jsonl").write_text(json.dumps(satz) + "\n", encoding="utf-8")
    leser = alle_quellen(tmp_path, tmp_path / "leer")[0]
    assert [s.text for t in leser.dateien() for s in leser.texte(t)] == ["a]52;c;QUJDb2J"]


def _bash() -> str:
    git = Path("C:/Program Files/Git/bin/bash.exe")
    pfad = str(git) if git.exists() else shutil.which("bash")
    if not pfad or (sys.platform == "win32" and not git.exists()):
        pytest.skip("keine bash")
    return pfad


@pytest.mark.parametrize("name", ["$(touch BOESE)", "`touch BOESE`", "a;touch BOESE", "a' b"])
def test_ordnername_ist_kein_befehl_in_bash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setattr(terminals, "sys", SimpleNamespace(platform="linux"))
    ordner = tmp_path / name
    ordner.mkdir()
    datei = startdatei(["touch angekommen"], ordner.as_posix(), ["echo", "x;touch BOESE"])
    lauf = subprocess.run(
        [_bash(), datei.as_posix()], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert lauf.stdout.strip() == "x;touch BOESE", lauf.stderr
    assert (ordner / "angekommen").exists()
    assert not list(tmp_path.rglob("BOESE"))


@pytest.mark.skipif(sys.platform != "win32", reason="cmd gibt es nur unter Windows")
@pytest.mark.parametrize("name", ["%PROBE%", "a&echo BOESE", "a b"])
def test_ordnername_ist_kein_befehl_in_cmd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv("PROBE", '"&echo BOESE&"')
    ordner = tmp_path / name
    ordner.mkdir()
    datei = startdatei(["echo da>angekommen"], str(ordner), ["echo", name])
    lauf = subprocess.run(["cmd", "/c", str(datei)], capture_output=True, text=True, check=False)
    assert (ordner / "angekommen").exists(), lauf.stdout + lauf.stderr
    assert "BOESE" not in lauf.stdout.replace("a&echo BOESE", "").split()


def test_semikolon_beginnt_in_wt_keinen_befehl(tmp_path: Path) -> None:
    terminal = Terminal(schluessel="wt", name="wt", programm="wt", system="win32")
    zeile = _zeile(terminal, tmp_path / "start.cmd", "C:\\a;calc")
    assert zeile[zeile.index("-d") + 1] == "C:\\a\\;calc"
