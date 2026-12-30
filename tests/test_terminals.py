"""Terminalwahl und die erzeugte Startdatei.

Der Kern der Sache ist die Datei: die Vorbereitungsbefehle duerfen NICHT
durch eine Befehlszeile wandern. Michaels Proxy-Einrichtung enthaelt
Anfuehrungszeichen und Gleichheitszeichen, und die muessten sonst zwei Shells
heil ueberstehen.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from chatterdome.kern.terminals import (
    AUTOMATISCH,
    TERMINALS,
    finde,
    startdatei,
    verfuegbare,
    vorbereitung,
)


class TestAuswahl:
    def test_automatisch_nimmt_das_erste_vorhandene(self) -> None:
        erwartet = verfuegbare()[0] if verfuegbare() else None
        assert finde(AUTOMATISCH) is erwartet

    def test_unbekannter_schluessel_ergibt_nichts(self) -> None:
        assert finde("emacs-shell") is None

    def test_nur_terminals_dieses_systems(self) -> None:
        """Ein Terminal eines fremden Systems darf nie als vorhanden gelten.

        Die Einstellungen wandern ueber claude-config auf alle Rechner - ohne
        die Pruefung stuende auf senza "Windows Terminal" zur Wahl.
        """
        assert all(t.system == sys.platform for t in verfuegbare())

    def test_jeder_schluessel_kommt_nur_einmal_vor(self) -> None:
        schluessel = [t.schluessel for t in TERMINALS]
        assert len(schluessel) == len(set(schluessel))


class TestVorbereitung:
    def test_leere_zeilen_fallen_weg(self) -> None:
        werte = {"terminal_vorbereitung": "set A=1\n\n   \nset B=2"}
        assert vorbereitung(werte) == ["set A=1", "set B=2"]

    def test_skript_laeuft_vor_den_zeilen(self) -> None:
        werte = {"terminal_skript": "/pfad/proxy.sh", "terminal_vorbereitung": "echo da"}
        schritte = vorbereitung(werte)
        assert len(schritte) == 2
        assert "proxy.sh" in schritte[0]
        assert schritte[1] == "echo da"

    def test_ohne_angaben_nichts(self) -> None:
        assert vorbereitung({}) == []


class TestStartdatei:
    def test_befehle_stehen_vor_dem_start(self, tmp_path: object) -> None:
        pfad = startdatei(["set HTTPS_PROXY=http://p:8080"], str(tmp_path),
                          ["chatterdome", "start"])
        inhalt = pfad.read_text(encoding="utf-8")
        assert inhalt.index("HTTPS_PROXY") < inhalt.index("chatterdome")

    def test_sonderzeichen_bleiben_unangetastet(self, tmp_path: object) -> None:
        """Genau dafuer gibt es die Datei.

        Eine Zeile mit Anfuehrungszeichen und Klammern waere in einer
        Befehlszeile durch zwei Shells gegangen und dabei zerlegt worden.
        """
        zeile = 'set NO_PROXY="localhost,127.0.0.1" & echo (fertig)'
        pfad = startdatei([zeile], str(tmp_path), ["chatterdome", "start"])
        assert zeile in pfad.read_text(encoding="utf-8")

    def test_wechselt_zuerst_ins_verzeichnis(self, tmp_path: object) -> None:
        pfad = startdatei([], str(tmp_path), ["chatterdome", "start"])
        zeilen = [z for z in pfad.read_text(encoding="utf-8").splitlines() if z.strip()]
        wechsel = next(i for i, z in enumerate(zeilen) if str(tmp_path) in z)
        assert wechsel < next(i for i, z in enumerate(zeilen) if "chatterdome" in z
                              and str(tmp_path) not in z)

    def test_argument_mit_leerzeichen_wird_gequotet(self, tmp_path: object) -> None:
        pfad = startdatei([], str(tmp_path), ["C:/Program Files/claude.exe", "--resume", "id-1"])
        inhalt = pfad.read_text(encoding="utf-8")
        assert '"C:/Program Files/claude.exe"' in inhalt or \
               "'C:/Program Files/claude.exe'" in inhalt

    def test_powershell_schreibt_ps1_mit_ps_syntax(self, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        """Ein PowerShell-Terminal braucht eine .ps1, keine Batch.

        powershell -File lehnt eine .cmd ab, und die Vorbereitungsbefehle sind
        PowerShell-Syntax ($env:...), die in einer Batch nicht laufen wuerde.
        """
        monkeypatch.setattr(sys, "platform", "win32")
        pfad = startdatei(["$env:HTTPS_PROXY = 'http://p:8080'"], str(tmp_path),
                          ["chatterdome", "start", "Peanut"], powershell=True)
        assert pfad.suffix == ".ps1"
        inhalt = pfad.read_text(encoding="utf-8-sig")
        assert "@echo off" not in inhalt                    # keine Batch-Syntax
        assert "Set-Location -LiteralPath" in inhalt
        assert "$env:HTTPS_PROXY" in inhalt                 # PS-Vorbefehl unangetastet
        assert "& 'chatterdome' 'start' 'Peanut'" in inhalt   # PS-Call-Operator


class TestZeilenenden:
    """Die Bytes der Startdatei, nicht ihr Text.

    Alle Tests oben lesen mit ``read_text``, und das vereinheitlicht die
    Zeilenenden beim Lesen - ein falsches Zeilenende faellt dort also gar
    nicht auf. Diese Tests lesen deshalb roh.
    """

    def test_cmd_hat_einfaches_crlf(self, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        """Ohne newline="" macht der Textmodus unter Windows \\r\\r\\n daraus."""
        monkeypatch.setattr(sys, "platform", "win32")
        pfad = startdatei([], str(tmp_path), ["chatterdome", "start"])
        rohdaten = pfad.read_bytes()
        assert b"\r\r\n" not in rohdaten
        assert b"\r\n" in rohdaten

    def test_ps1_hat_einfaches_crlf(self, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        monkeypatch.setattr(sys, "platform", "win32")
        pfad = startdatei([], str(tmp_path), ["chatterdome", "start"], powershell=True)
        rohdaten = pfad.read_bytes()
        assert rohdaten.startswith(b"\xef\xbb\xbf")   # BOM fuer PowerShell 5.1
        assert b"\r\r\n" not in rohdaten
        assert b"\r\n" in rohdaten

    def test_sh_hat_kein_cr(self, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        """Eine .sh vertraegt kein CR, auch nicht unter Windows erzeugt."""
        monkeypatch.setattr(sys, "platform", "linux")
        pfad = startdatei([], str(tmp_path), ["chatterdome", "start"])
        assert b"\r" not in pfad.read_bytes()


class TestEindeutigeStartdatei:
    """Drei Starts kurz hintereinander duerfen sich nicht ueberschreiben (28.09.2026)."""

    def test_jeder_aufruf_eigene_datei(self, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        monkeypatch.setattr(sys, "platform", "win32")
        pfade = [startdatei([], str(tmp_path), ["chatterdome", "start", n])
                 for n in ("A", "B", "C")]
        assert len({p for p in pfade}) == 3
        for pfad, name in zip(pfade, ("A", "B", "C"), strict=True):
            assert pfad.read_text(encoding="utf-8").rstrip().endswith(f"start {name}")


@pytest.mark.skipif(sys.platform != "win32", reason="Batch-Datei")
class TestBatchOrdner:
    def _lauf(self, ordner: Path) -> subprocess.CompletedProcess[bytes]:
        datei = startdatei([], str(ordner), ["echo", "gelaufen"])
        # 850 ist die Codepage einer deutschen Konsole.
        return subprocess.run(["cmd", "/c", f"chcp 850 >nul & {datei}"], capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=30, check=False)

    def test_ordner_mit_umlaut_wird_gefunden(self, tmp_path: Path) -> None:
        ordner = tmp_path / "Büro Ö"
        ordner.mkdir()
        lauf = self._lauf(ordner)
        # Ein gescheitertes cd meldet sich nur auf stderr, das echo liefe trotzdem.
        assert (b"gelaufen" in lauf.stdout, lauf.stderr) == (True, b"")

    def test_fehlt_der_ordner_startet_nichts(self, tmp_path: Path) -> None:
        lauf = self._lauf(tmp_path / "weg")
        assert b"gelaufen" not in lauf.stdout
        assert lauf.returncode != 0
