"""Bausteine des Ablaufs, die ohne echte Fenster pruefbar sind."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from chatterdome import debatte_ablauf
from chatterdome.debatte_ablauf import Ergebnis, Verbrauchszaehler, _json_antwort
from chatterdome.kern.debatte import Beitrag, Diskussion, Teilnehmer, Verbrauch
from chatterdome.kern.diskussionsarchiv import Diskussionsarchiv
from chatterdome.kern.lokale_quelle import LokaleQuelle
from chatterdome.kern.modelle import Agent, Bestand


def _zeile(kennung: str, ein: int, cache: int, aus: int) -> str:
    return json.dumps({
        "type": "assistant", "timestamp": "2026-09-28T17:00:00Z", "sessionId": "s-1",
        "requestId": kennung,
        "message": {"usage": {"input_tokens": ein, "cache_creation_input_tokens": 0,
                              "cache_read_input_tokens": cache, "output_tokens": aus}},
    }) + "\n"


class TestJsonAntwort:
    def test_text_und_verbrauch(self) -> None:
        # Aufbau wie bei einem echten Aufruf am 28.09.2026.
        roh = json.dumps({"type": "result", "result": " OK \n", "usage": {
            "input_tokens": 2, "cache_creation_input_tokens": 36004,
            "cache_read_input_tokens": 15428, "output_tokens": 4}})
        assert _json_antwort(roh) == ("OK", Verbrauch(36006, 15428, 4))

    def test_kein_json_ist_reiner_text(self) -> None:
        assert _json_antwort("Einfach Text\n") == ("Einfach Text", Verbrauch())


class TestVerbrauchszaehler:
    def test_zaehlt_nur_was_nach_dem_eintritt_dazukam(self, tmp_path: Path) -> None:
        datei = tmp_path / "projekt" / "s-1.jsonl"
        datei.parent.mkdir()
        datei.write_text(_zeile("r-alt", 999, 999, 999), encoding="utf-8")
        zaehler = Verbrauchszaehler(tmp_path)
        zaehler.merken("s-1")
        with datei.open("a", encoding="utf-8") as strom:
            strom.write(_zeile("r-1", 10, 100, 1))
            # Derselbe Antwortzug steht mehrfach im Transkript, nur der letzte zaehlt.
            strom.write(_zeile("r-2", 20, 200, 1))
            strom.write(_zeile("r-2", 20, 200, 5))
        assert zaehler.stand() == Verbrauch(30, 300, 6)

    def test_frische_sitzung_zaehlt_ab_dem_ersten_byte(self, tmp_path: Path) -> None:
        datei = tmp_path / "projekt" / "s-1.jsonl"
        datei.parent.mkdir()
        datei.write_text(_zeile("r-1", 10, 100, 1), encoding="utf-8")
        zaehler = Verbrauchszaehler(tmp_path)
        zaehler.merken("s-1", frisch=True)
        assert zaehler.stand() == Verbrauch(10, 100, 1)

    def test_transkript_das_erst_spaeter_entsteht(self, tmp_path: Path) -> None:
        zaehler = Verbrauchszaehler(tmp_path)
        zaehler.merken("s-1")
        assert zaehler.stand() == Verbrauch()
        datei = tmp_path / "projekt" / "s-1.jsonl"
        datei.parent.mkdir()
        datei.write_text(_zeile("r-1", 10, 100, 1), encoding="utf-8")
        assert zaehler.stand() == Verbrauch(10, 100, 1)


class TestEinmalaufruf:
    def _claude(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, skript: str) -> None:
        """Setzt ein Python-Skript an die Stelle von claude, unter Windows als .cmd-Wrapper."""
        (tmp_path / "claude.py").write_text(skript, encoding="utf-8")
        if sys.platform == "win32":
            datei = tmp_path / "claude.cmd"
            datei.write_text(f'@"{sys.executable}" "{tmp_path / "claude.py"}" %*\n',
                             encoding="utf-8")
        else:
            datei = tmp_path / "claude"
            datei.write_text(f'#!/bin/sh\n"{sys.executable}" "{tmp_path / "claude.py"}" "$@"\n',
                             encoding="utf-8")
            datei.chmod(0o755)
        monkeypatch.setenv("CLAUDE_CODE_EXECPATH", str(datei))

    def test_modell_und_auftrag_kommen_an(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._claude(tmp_path, monkeypatch, "import json, sys\n"
                     "sys.stdin.reconfigure(encoding='utf-8')\n"
                     "print(json.dumps({'result': sys.stdin.read() + '|' + ' '.join(sys.argv)}))")
        mit = debatte_ablauf.claude_einmal("Grüße", tmp_path, "haiku")[0]
        assert mit.startswith("Grüße|") and "--model haiku" in mit
        assert "--model" not in debatte_ablauf.claude_einmal("x", tmp_path)[0]

    def test_frist_beendet_auch_das_programm_unter_dem_wrapper(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._claude(tmp_path, monkeypatch, "import time; time.sleep(20)")
        monkeypatch.setattr(debatte_ablauf, "ZUSAMMENFASSUNG_FRIST", 1.0)
        beginn = time.monotonic()
        text, grund, _ = debatte_ablauf.claude_einmal("x", tmp_path)
        assert text == "" and "Zeitüberschreitung" in grund
        assert time.monotonic() - beginn < 10


class Welt(LokaleQuelle):
    """Bestand, Starter und Fenster in einem - ohne einen einzigen echten Prozess."""

    def __init__(self) -> None:
        super().__init__(["gibt-es-nicht"])
        self.agenten = [self._agent_("Tamino", "s-tamino", 1)]
        self.gestartet: list[str] = []
        self.beendet: list[int] = []
        self.gestoppt: list[str] = []
        self.start_fehler_ab = 99
        self.unsichtbar = False
        self.blicke_blind = 0

    @staticmethod
    def _agent_(name: str, sitzung: str, pid: int) -> Agent:
        return Agent(name=name, status="idle", rechner="HIER", session_id=sitzung, pid=pid,
                     modell="claude-x")

    def bestand(self, *, mesh: bool = False, tokens: bool = False) -> Bestand:
        if self.blicke_blind:
            self.blicke_blind -= 1
            return Bestand(rechner="HIER", zeit="", vollstaendig=False)
        return Bestand(rechner="HIER", zeit="", agenten=list(self.agenten))

    def stoppen(self, name: str) -> str:
        self.gestoppt.append(name)
        return ""

    def starten(self, name: str = "", *, claude_argumente: list[str], **_: Any) -> str:
        if len(self.gestartet) + 1 >= self.start_fehler_ab:
            return "kein Terminal"
        kennung = claude_argumente[claude_argumente.index("--session-id") + 1]
        self.gestartet.append(kennung)
        nummer = len(self.gestartet)
        # Der Anwender oeffnet im selben Moment ein eigenes Fenster - und es
        # steht im Bestand VOR der gestarteten Sitzung.
        self.agenten.append(self._agent_(f"Fremd{nummer}", f"fremd-{nummer}", 900 + nummer))
        if not self.unsichtbar:
            self.agenten.append(self._agent_(name or f"Neu{nummer}", kennung, 100 + nummer))
        return ""

    def fenster(self, pid: int) -> str:
        self.beendet.append(pid)
        self.agenten = [a for a in self.agenten if a.pid != pid]
        return ""


@pytest.fixture
def welt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Welt:
    w = Welt()
    monkeypatch.setattr(debatte_ablauf, "rechner", lambda: "HIER")
    monkeypatch.setattr(debatte_ablauf, "ablage", lambda: tmp_path)
    monkeypatch.setattr(debatte_ablauf, "starte_lokal", w.starten)
    monkeypatch.setattr(debatte_ablauf, "fenster_beenden", w.fenster)
    monkeypatch.setattr(debatte_ablauf, "pid_mit_argument", lambda _k: 0)
    monkeypatch.setattr(debatte_ablauf, "claude_einmal",
                        lambda *_a: ("Kurz.", "", Verbrauch()))
    for name, wert in (("ANLAUF", 0.0), ("BLICK", 0.01), ("STARTFRIST", 0.1), ("NACHFRIST", 0.1)):
        monkeypatch.setattr(debatte_ablauf, name, wert)
    return w


def _moderation(monkeypatch: pytest.MonkeyPatch, fehler: Exception | None = None) -> None:
    def moderieren(d: Diskussion, _kanal: object, *, beim_beitrag: Any, **_: Any) -> Diskussion:
        d.beitraege.append(Beitrag(1, d.teilnehmer[0].name, "Gesagt.", ""))
        beim_beitrag(d.beitraege[-1])
        if fehler is not None:
            raise fehler
        d.ende = "fertig"
        return d

    monkeypatch.setattr(debatte_ablauf, "moderieren", moderieren)


class TestEigeneSitzungen:
    def _lauf(self, welt: Welt, tmp_path: Path, neu: int = 2, **werte: Any) -> Ergebnis:
        self.meldungen: list[str] = []
        d = werte.pop("diskussion", None) or Diskussion("Thema?", [Teilnehmer("Tamino")])
        return debatte_ablauf.ausfuehren(
            d, [Teilnehmer(f"neu-{i}", f"Rolle {i}") for i in range(neu)], quelle=welt,
            archiv=Diskussionsarchiv(tmp_path / "a.db"), melden=self.meldungen.append,
            zaehler=Verbrauchszaehler(tmp_path), **werte)

    def test_fremdes_fenster_bleibt_unangetastet(
        self, welt: Welt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _moderation(monkeypatch)
        d = self._lauf(welt, tmp_path).diskussion
        assert [(t.name, t.rolle) for t in d.teilnehmer] == [
            ("Tamino", ""), ("Neu1", "Rolle 0"), ("Neu2", "Rolle 1")]
        assert [t.sitzung for t in d.teilnehmer] == ["s-tamino", *welt.gestartet]
        assert welt.beendet == [101, 102]
        assert welt.gestoppt == []

    def test_wiederbelebter_traegt_die_neue_sitzung(
        self, welt: Welt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _moderation(monkeypatch)
        alt = Teilnehmer("Maria", sitzung="s-alt")
        fern = Teilnehmer("Lino", rechner="DORT")
        d = Diskussion("Thema?", [Teilnehmer("Tamino"), alt, fern])
        self._lauf(welt, tmp_path, 0, diskussion=d, wiederbeleben=[alt, fern])
        assert (alt.name, [alt.sitzung]) == ("Maria", welt.gestartet)
        assert welt.beendet == [101]

    def test_teilstart_raeumt_den_ersten_auf(self, welt: Welt, tmp_path: Path) -> None:
        welt.start_fehler_ab = 2
        assert "kein Terminal" in self._lauf(welt, tmp_path).fehler
        assert welt.beendet == [101]

    def test_gescheiterte_abfrage_beim_aufraeumen(
        self, welt: Welt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _moderation(monkeypatch, RuntimeError("x"))
        blind = debatte_ablauf.aufraeumen

        def aufraeumen(quelle: Any, starts: Any) -> list[str]:
            welt.blicke_blind = 2
            return blind(quelle, starts)

        monkeypatch.setattr(debatte_ablauf, "aufraeumen", aufraeumen)
        self._lauf(welt, tmp_path)
        assert welt.beendet == [101, 102]

    def test_nie_aufgetaucht_wird_gemeldet(self, welt: Welt, tmp_path: Path) -> None:
        welt.unsichtbar = True
        assert "erst 0 von 1" in self._lauf(welt, tmp_path, 1).fehler
        assert welt.beendet == []
        assert any("von Hand schließen" in m for m in self.meldungen)

    def test_nie_aufgetaucht_aber_als_prozess_zu_finden(
        self, welt: Welt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        welt.unsichtbar = True
        monkeypatch.setattr(debatte_ablauf, "pid_mit_argument",
                            lambda k: 555 if k in welt.gestartet else 0)
        self._lauf(welt, tmp_path, 1)
        assert welt.beendet == [555]

    def test_stopp_waehrend_des_wartens(
        self, welt: Welt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(debatte_ablauf, "STARTFRIST", 30.0)
        stopp = threading.Event()
        echt = welt.starten

        def starten(name: str = "", **werte: Any) -> str:
            stopp.set()
            return echt(name, **werte)

        monkeypatch.setattr(debatte_ablauf, "starte_lokal", starten)
        beginn = time.monotonic()
        assert "gestoppt" in self._lauf(welt, tmp_path, stopp=stopp).fehler
        assert time.monotonic() - beginn < 10
        assert len(welt.gestartet) == 1 and welt.beendet == [101]

    def test_ausnahme_endet_als_ergebnis_mit_protokoll(
        self, welt: Welt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _moderation(monkeypatch, RuntimeError("kaputt"))
        ergebnis = self._lauf(welt, tmp_path)
        assert "kaputt" in ergebnis.fehler
        assert ergebnis.protokoll is not None
        assert "Gesagt." in ergebnis.protokoll.read_text(encoding="utf-8")
        assert welt.beendet == [101, 102]

    def test_protokoll_steht_schon_vor_der_zusammenfassung(
        self, welt: Welt, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _moderation(monkeypatch)
        gesehen: list[str] = []

        def einmal(*_args: object) -> tuple[str, str, Verbrauch]:
            gesehen.extend(p.read_text(encoding="utf-8") for p in tmp_path.glob("*.md"))
            return "Kurz gesagt.", "", Verbrauch()

        monkeypatch.setattr(debatte_ablauf, "claude_einmal", einmal)
        ergebnis = self._lauf(welt, tmp_path)
        assert len(gesehen) == 1 and "Gesagt." in gesehen[0]
        assert ergebnis.protokoll is not None
        assert "Kurz gesagt." in ergebnis.protokoll.read_text(encoding="utf-8")
        assert len(list(tmp_path.glob("*.md"))) == 1
