"""Mitlesen im Agenten-Reiter: Abschnitte, Recap, Zeitachse und Bedienung."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from stille_quelle import StilleQuelle
from textual.app import App, ComposeResult

import chatterdome.tui as tui_paket
from chatterdome.kern import gespraech as modul
from chatterdome.kern.gespraech import Abschnitt, Eintrag, Gespraech, recap, schlicht
from chatterdome.kern.lokale_quelle import LokaleQuelle
from chatterdome.kern.modelle import Agent, Auftrag, Ereignis
from chatterdome.tui.app import ChatterdomeApp
from chatterdome.tui.widgets.recap_panel import RecapPanel
from chatterdome.tui.widgets.verlauf_panel import Blase, Fruehere, VerlaufPanel


def _e(ort: int, art: str, text: str = "", **mehr: Any) -> Eintrag:
    zeit = f"2026-12-30T02:{ort // 60:02d}:{ort % 60:02d}Z"
    return Eintrag(ort=ort, teil=0, zeit=zeit, art=art, text=text, **mehr)


def _g(*eintraege: Eintrag, anfang: int = 0) -> Gespraech:
    ende = eintraege[-1].ort + 1 if eintraege else 0
    return Gespraech("s1", "TESTHOST", list(eintraege), anfang, ende)


async def _bis(pilot: Any, bedingung: Callable[[], bool], grenze: float = 10.0) -> None:
    ende = time.monotonic() + grenze
    while not bedingung():
        assert time.monotonic() < ende, "Zustand nicht erreicht"
        await pilot.pause(0.02)


class TestAbschnitte:
    def test_neues_haengt_sich_an(self) -> None:
        g = Gespraech("s1")
        assert g.uebernehmen(Abschnitt([_e(5, "nutzer", "a")], 5, 10, neu=True))
        assert g.uebernehmen(Abschnitt([_e(10, "agent", "b")], 10, 20))
        assert [e.text for e in g.eintraege] == ["a", "b"]
        assert (g.anfang, g.ende, g.fruehere) == (5, 20, True)

    def test_ueberholte_antwort_verdoppelt_nichts(self) -> None:
        g = _g(_e(5, "nutzer", "a"))
        doppelt = Abschnitt([_e(5, "nutzer", "a")], 5, 6)
        assert not g.uebernehmen(doppelt)
        assert len(g.eintraege) == 1

    def test_fehler_laesst_stehen_was_da_ist(self) -> None:
        g = _g(_e(5, "nutzer", "a"))
        assert g.uebernehmen(Abschnitt(fehler="weg"))
        assert g.eintraege and g.fehler == "weg"
        assert g.uebernehmen(Abschnitt([], 6, 6)), "der Fehler ist vorbei, das ist zu sehen"
        assert not g.fehler

    def test_voranstellen_nur_lueckenlos(self) -> None:
        g = _g(_e(50, "agent", "b"), anfang=50)
        assert not g.voranstellen(Abschnitt([_e(1, "nutzer")], 0, 40))
        assert g.voranstellen(Abschnitt([_e(1, "nutzer", "a")], 0, 50))
        assert not g.fruehere

    def test_kuerzen_trennt_keine_zeile(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(modul, "HOECHSTENS", 4)
        monkeypatch.setattr(modul, "NACH_KUERZUNG", 2)
        zwei = [Eintrag(3, teil, "", "agent", str(teil)) for teil in range(2)]
        g = _g(_e(1, "nutzer"), _e(2, "agent"), *zwei, _e(4, "agent"))
        g.kuerzen()
        assert [e.ort for e in g.eintraege] == [3, 3, 4]
        assert g.anfang == 3


class TestRecap:
    def test_rueckblick_von_claude_code_geht_vor(self) -> None:
        r = recap([_e(1, "nutzer", "Bau **das**"), _e(2, "agent", "Fertig."),
                   _e(3, "rueckblick", "Das ist gebaut.")])
        assert (r.auftrag, r.stand) == ("Bau das", "Das ist gebaut.")

    def test_alter_rueckblick_zaehlt_nicht(self) -> None:
        r = recap([_e(1, "nutzer", "eins"), _e(2, "rueckblick", "alt"),
                   _e(3, "nutzer", "zwei"), _e(4, "agent", "# Neu\n\nMehr")])
        assert (r.auftrag, r.stand) == ("zwei", "Neu")

    def test_offene_frage_nur_wenn_danach_nichts_kam(self) -> None:
        frage = _e(2, "agent", "Alles erledigt.\n\nIst gut. Soll ich `pushen`?")
        assert recap([_e(1, "nutzer", "x"), frage]).frage == "Soll ich pushen?"
        weiter = _e(3, "werkzeug", "push", werkzeug="Bash")
        assert recap([_e(1, "nutzer", "x"), frage, weiter]).frage == ""

    def test_dateien_ohne_ordner_und_ohne_doppelte(self) -> None:
        dateien = [_e(i + 2, "werkzeug", datei=f"C:\\a/{n}.py", werkzeug="Edit")
                   for i, n in enumerate("aabcdef")]
        r = recap([_e(1, "nutzer", "x"), *dateien])
        assert r.dateien == ("b.py", "c.py", "d.py", "e.py", "f.py")
        assert r.weitere_dateien == 1

    def test_ohne_alles_ist_er_leer(self) -> None:
        assert not recap([])
        assert not recap([_e(1, "hinweis", "x")])

    def test_schlicht(self) -> None:
        assert schlicht("## Titel\n- [Link](http://x) `a`\n```\ncode\n```") == "Titel Link a"


class TestQuelle:
    def test_ohne_zuwachs_startet_kein_prozess(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        datei = tmp_path / "s1.jsonl"
        datei.write_bytes(b"12345\n")
        monkeypatch.setattr(
            "chatterdome.kern.lokale_quelle.claude_transkript", lambda _s: datei)
        quelle = LokaleQuelle(["gibt-es-nicht"])
        assert quelle.gespraech("s1", ab=6) == Abschnitt(anfang=6, ende=6)
        assert quelle.gespraech("s1", ab=3).fehler, "bei Zuwachs wird wirklich gefragt"

    def test_fern_geht_der_rechner_mit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        quelle = LokaleQuelle(["x"])
        gerufen: list[list[str]] = []

        def antwort(args: list[str]) -> tuple[dict[str, Any], str]:
            gerufen.append(args)
            return {"anfang": 1, "ende": 2, "neu": True, "eintraege": [
                {"ort": 1, "teil": 0, "zeit": "z", "art": "post", "text": "t", "von": "P"}]}, ""

        monkeypatch.setattr(quelle, "_json", antwort)
        a = quelle.gespraech("s1", rechner="ANDERER", vor=9)
        assert gerufen == [
            ["transcript", "--session", "s1", "--before", "9", "--host", "ANDERER"]]
        assert a.eintraege == [Eintrag(1, 0, "z", "post", "t", von="P")]


class NurVerlauf(App[None]):
    CSS_PATH = Path(tui_paket.__file__).parent / "app.tcss"

    def compose(self) -> ComposeResult:
        yield VerlaufPanel(id="verlauf")


def _auftrag(kennung: str, ts: str, zustand: str = "completed") -> Auftrag:
    return Auftrag(auftrag_id=kennung, zustand=zustand, an="Petra", text="Bus",
                   verlauf=[Ereignis(art="auftrag", ts=ts, von="Ich", an="Petra", text="Bus")])


class TestZeitachse:
    async def test_auftraege_stehen_zwischen_den_eintraegen(self) -> None:
        app = NurVerlauf()
        async with app.run_test(size=(100, 40)) as pilot:
            panel = app.query_one(VerlaufPanel)
            panel.gespraech_zeigen("Petra", _g(
                _e(10, "nutzer", "erste"), _e(20, "werkzeug", "a", werkzeug="Bash"),
                _e(21, "fehler", "kaputt"), _e(40, "agent", "zweite"),
                _e(50, "nutzer", "[Bus] id bus-1 Text"), anfang=5))
            panel.zeigen("Petra", [
                _auftrag("bus-1", "2026-12-30T02:00:30Z"),
                _auftrag("alt", "2026-12-29T00:00:00Z"),
                _auftrag("alt-offen", "2026-12-29T00:00:00Z", "submitted")])
            await _bis(pilot, lambda: len(panel.query(Blase)) == 5)
            orte = [b.schluessel for b in panel.query(Blase)]
            assert orte == ["alt-offen/0", "10:0", "20:0", "bus-1/0", "40:0"]
            assert "kaputt" in panel.sichtbarer_text()

    async def test_mitlesen_laesst_die_leseposition_in_ruhe(self) -> None:
        app = NurVerlauf()
        async with app.run_test(size=(80, 20)) as pilot:
            panel = app.query_one(VerlaufPanel)
            viele = [_e(i, "agent", f"Antwort {i}") for i in range(100, 140)]
            panel.gespraech_zeigen("P", _g(*viele, anfang=100))
            await _bis(pilot, lambda: 0 < panel.max_scroll_y == panel.scroll_y)
            vorher = panel.max_scroll_y
            panel.gespraech_zeigen("P", _g(*viele, _e(140, "agent", "neu"), anfang=100))
            await _bis(pilot, lambda: vorher < panel.max_scroll_y == panel.scroll_y)

            panel.scroll_to(y=30, animate=False)
            await _bis(pilot, lambda: panel.scroll_y == 30)
            blase = next(b for b in panel.query(Blase) if b.region.y >= panel.region.y)
            stelle = blase.region.y
            davor = [_e(i, "agent", f"Davor {i}") for i in range(80, 100)]
            panel.gespraech_zeigen(
                "P", _g(*davor, *viele, _e(140, "agent", "neu"), anfang=80))
            await _bis(pilot, lambda: panel.scroll_y > 30 and blase.region.y == stelle)
            for _ in range(5):
                await pilot.pause(0.02)
            assert blase.region.y == stelle

    async def test_hochblaettern_gewinnt_gegen_neues(self) -> None:
        app = NurVerlauf()
        async with app.run_test(size=(80, 20)) as pilot:
            panel = app.query_one(VerlaufPanel)
            viele = [_e(i, "agent", f"A {i}") for i in range(40)]
            panel.gespraech_zeigen("P", _g(*viele))
            await _bis(pilot, lambda: 0 < panel.max_scroll_y == panel.scroll_y)
            # Neues trifft ein, und noch vor dem Zeichnen wird geblaettert.
            panel.gespraech_zeigen("P", _g(*viele, _e(40, "agent", "neu")))
            panel.scroll_to(y=10, animate=False, immediate=True)
            await _bis(pilot, lambda: len(panel.query(Blase)) == 41)
            for _ in range(5):
                await pilot.pause(0.02)
            assert panel.scroll_y == 10

    async def test_bleibt_am_ende_wenn_der_platz_schrumpft(self) -> None:
        app = NurVerlauf()
        async with app.run_test(size=(80, 30)) as pilot:
            panel = app.query_one(VerlaufPanel)
            panel.styles.height = 20
            panel.gespraech_zeigen("P", _g(*[_e(i, "agent", f"A {i}") for i in range(40)]))
            await _bis(pilot, lambda: 0 < panel.max_scroll_y == panel.scroll_y)
            vorher = panel.max_scroll_y
            panel.styles.height = 10
            await _bis(pilot, lambda: panel.max_scroll_y > vorher)
            await _bis(pilot, lambda: panel.scroll_y == panel.max_scroll_y)

            panel.scroll_to(y=5, animate=False)
            await _bis(pilot, lambda: panel.scroll_y == 5)
            panel.styles.height = 15
            await _bis(pilot, lambda: panel.max_scroll_y < vorher + 10)
            await pilot.pause(0.1)
            assert panel.scroll_y == 5, "wer oben liest, bleibt oben"

    async def test_fremdtext_reisst_nichts_um(self) -> None:
        app = NurVerlauf()
        async with app.run_test(size=(80, 30)) as pilot:
            panel = app.query_one(VerlaufPanel)
            gift = "[/b] [@click=app.quit]x[/] <b> | a | b\n|--\n```"
            panel.gespraech_zeigen("P", _g(*[
                _e(i, art, gift, werkzeug=gift, von=gift)
                for i, art in enumerate(["nutzer", "agent", "werkzeug", "post", "hinweis",
                                         "rueckblick", "schnitt", "unbekannt"])]))
            await _bis(pilot, lambda: len(panel.query(Blase)) == 8)
            assert gift in panel.sichtbarer_text()

    async def test_ansicht_leeren_laesst_neues_durch(self) -> None:
        app = NurVerlauf()
        async with app.run_test(size=(80, 30)) as pilot:
            panel = app.query_one(VerlaufPanel)
            alt = [_e(1, "nutzer", "alt")]
            panel.gespraech_zeigen("P", _g(*alt))
            panel.ansicht_leeren()
            panel.gespraech_zeigen("P", _g(*alt, _e(2, "agent", "neu")))
            await _bis(pilot, lambda: len(panel.query(Blase)) == 1)
            assert "neu" in panel.sichtbarer_text() and "alt" not in panel.sichtbarer_text()
            panel.alles_zeigen()
            assert "alt" in panel.sichtbarer_text()


def _agent(name: str, sitzung: str, rechner: str = "TESTHOST") -> Agent:
    return Agent(name=name, status="idle", rechner=rechner, session_id=sitzung)


def _app(quelle: StilleQuelle) -> ChatterdomeApp:
    app = ChatterdomeApp(quelle)
    app._frage_disclaimer = lambda: None  # type: ignore[method-assign]
    return app


class TestInDerApp:
    async def test_auswahl_laedt_und_liest_mit(self) -> None:
        quelle = StilleQuelle([_agent("Anna", "s1"), _agent("Bert", "s2", "SENZA")])
        quelle.abschnitte = [
            Abschnitt([_e(5, "nutzer", "Bau das")], 5, 10, neu=True),
            Abschnitt([_e(10, "agent", "Gebaut. Passt es?")], 10, 20),
            Abschnitt([_e(1, "nutzer", "davor")], 0, 5),
        ]
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            panel = app.query_one("#verlauf", VerlaufPanel)
            await _bis(pilot, lambda: "Gebaut" in panel.sichtbarer_text())
            assert quelle.gespraech_fragen[:2] == [("s1", "", None, None), ("s1", "", 10, None)]
            assert "Passt es?" in app.query_one("#recap", RecapPanel).klartext

            await pilot.click(Fruehere)
            await _bis(pilot, lambda: "davor" in panel.sichtbarer_text())
            assert ("s1", "", None, 5) in quelle.gespraech_fragen
            await _bis(pilot, lambda: not panel.query(Fruehere))

            quelle.abschnitte = [Abschnitt(fehler="SENZA schläft")]
            app._auswahl_uebernehmen(quelle.stand.agenten[1])
            assert "Gebaut" not in panel.sichtbarer_text(), "nichts vom vorigen Agenten"
            await _bis(pilot, lambda: app._gespraech.fehler == "SENZA schläft")
            assert ("s2", "SENZA", None, None) in quelle.gespraech_fragen
            assert not app.query_one("#recap", RecapPanel).display

    async def test_recap_merkt_sich_eingeklappt(self) -> None:
        quelle = StilleQuelle([_agent("Anna", "s1")])
        quelle.abschnitte = [Abschnitt([_e(5, "nutzer", "Bau das")], 0, 10, neu=True)]
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            recap_panel = app.query_one("#recap", RecapPanel)
            await _bis(pilot, lambda: recap_panel.display and recap_panel.region.area > 0)
            await pilot.click("#recap")
            await _bis(pilot, lambda: recap_panel.has_class("-zu"))
            assert app._einstellungen.laden()["recap_offen"] is False


@pytest.mark.parametrize("stueck", ["[", "[a]("])
def test_viele_klammern_halten_die_oberflaeche_nicht_auf(stueck: str) -> None:
    """Vor dem 30.12.2026 wuchs die Zeit quadratisch: 1,5 s bei dieser Eingabe."""
    kurz, lang = stueck * (2_500 // len(stueck)), stueck * (20_000 // len(stueck))

    def dauer(text: str) -> float:
        def einmal() -> float:
            beginn = time.perf_counter()
            assert schlicht(text) == text
            return time.perf_counter() - beginn

        return min(einmal() for _ in range(3))

    # Achtmal so viel Text: linear waere Faktor 8, quadratisch 64.
    assert dauer(lang) < 30 * max(dauer(kurz), 0.0001)


def test_ein_link_verliert_nur_die_adresse() -> None:
    assert schlicht("siehe [die Doku](https://example.com) dort") == "siehe die Doku dort"
