"""Der Starter darf die Marker der startenden Claude-Sitzung nicht vererben (28.09.2026)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from chatterdome.kern import terminals
from chatterdome.tui import starter, wt_tab
from chatterdome.tui.starter import saubere_umgebung


def test_sitzungsmarker_fallen_weg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_CHILD_SESSION", "1")
    monkeypatch.setenv("CLAUDE_CODE_MESSAGING_SOCKET", "\\\\.\\pipe\\fremd")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_PID", "4711")
    umgebung = {k.upper() for k in saubere_umgebung()}
    assert "CLAUDE_CODE_CHILD_SESSION" not in umgebung
    assert "CLAUDE_CODE_MESSAGING_SOCKET" not in umgebung
    assert "CLAUDECODE" not in umgebung
    assert "CLAUDE_PID" not in umgebung


def test_alles_andere_bleibt(monkeypatch: pytest.MonkeyPatch) -> None:
    # Proxy und eigene Variablen braucht der neue Agent weiterhin.
    monkeypatch.setenv("HTTPS_PROXY", "http://p:8080")
    monkeypatch.setenv("CLAUDE_INSTANZ_NAME", "Marga")
    umgebung = saubere_umgebung()
    assert umgebung["HTTPS_PROXY"] == "http://p:8080"
    assert umgebung["CLAUDE_INSTANZ_NAME"] == "Marga"


def test_pfad_zur_binaerdatei_bleibt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", "C:/claude.exe")
    assert saubere_umgebung()["CLAUDE_CODE_EXECPATH"] == "C:/claude.exe"


@pytest.fixture
def geoeffnet(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], Path]]:
    """Faengt den Terminalaufruf ab. Der Name kommt vom echten starte.mjs."""
    aufrufe: list[tuple[list[str], Path]] = []

    def merken(zeile: list[str], **_: object) -> None:
        aufrufe.append((zeile, next(Path(t) for t in zeile if "start-" in t)))

    wt = terminals.Terminal("wt", "Windows Terminal", "wt", sys.platform)
    monkeypatch.setattr(terminals.Terminal, "vorhanden", True)
    monkeypatch.setattr(starter, "finde", lambda _: wt)
    monkeypatch.setattr(starter, "aktiver_tab", lambda: 7)
    monkeypatch.setattr(subprocess, "Popen", merken)
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", "/opt/claude")
    return aufrufe


def test_startdatei_ruft_claude_ohne_zwischenprozess(
    monkeypatch: pytest.MonkeyPatch, geoeffnet: list[tuple[list[str], Path]], tmp_path: Path
) -> None:
    monkeypatch.setattr(starter, "_name_holen", lambda wunsch: (wunsch or "Neri", ""))
    fehler = starter.starte_lokal(
        verzeichnis=str(tmp_path), einstellungen={},
        claude_argumente=["--session-id", "s1"], im_hintergrund=True)
    assert fehler == ""
    zeile, datei = geoeffnet[0]
    text = datei.read_text(encoding="utf-8")
    assert "node" not in text and "chatterdome.mjs" not in text
    assert text.rstrip().endswith("/opt/claude -n Neri --session-id s1")
    assert "CLAUDE_INSTANZ_NAME=Neri" in text
    assert zeile[-4:] == [";", "focus-tab", "-t", "7"]


def test_ohne_hintergrund_kommt_der_neue_tab_nach_vorn(
    geoeffnet: list[tuple[list[str], Path]], tmp_path: Path
) -> None:
    starter.starte_resume("s1", str(tmp_path), {})
    assert "focus-tab" not in geoeffnet[0][0]


@pytest.mark.parametrize("ausgabe", ["", "Neri & calc", "Neri\nBeate"])
def test_unbrauchbarer_name_startet_nichts(
    monkeypatch: pytest.MonkeyPatch, geoeffnet: list[tuple[list[str], Path]], ausgabe: str
) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: subprocess.CompletedProcess(
        [], 0, ausgabe, ""))
    assert starter.starte_lokal(einstellungen={}) != ""
    assert geoeffnet == []


def test_starte_mjs_nennt_nur_den_namen(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CODE_EXECPATH", str(tmp_path / "gibt-es-nicht"))
    assert starter._name_holen("Testname") == ("Testname", "")
    name, fehler = starter._name_holen("")
    assert name and fehler == ""


def test_ohne_windows_terminal_wird_kein_tab_gesucht(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WT_SESSION", raising=False)
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: pytest.fail("fragt trotzdem"))
    assert wt_tab.aktiver_tab() is None


@pytest.mark.skipif(sys.platform != "win32", reason="cmd gibt es nur unter Windows")
def test_name_kommt_an_und_bleibt_nicht_in_der_shell(tmp_path: Path) -> None:
    datei = terminals.startdatei(
        [], str(tmp_path), ["cmd", "/c", "echo innen=%CLAUDE_INSTANZ_NAME%".replace("%", "^%")],
        name="Neri")
    text = datei.read_text(encoding="utf-8").replace("^%%", "%")
    datei.write_text(text, encoding="utf-8", newline="")
    umgebung = {k: v for k, v in os.environ.items() if k != "CLAUDE_INSTANZ_NAME"}
    lauf = subprocess.run(
        ["cmd", "/c", f"call {datei} & set CLAUDE_INSTANZ_NAME"],
        capture_output=True, text=True, env=umgebung, check=False)
    assert "innen=Neri" in lauf.stdout
    assert "CLAUDE_INSTANZ_NAME=Neri" not in lauf.stdout
