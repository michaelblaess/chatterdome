"""Die Oberflaeche trifft den Richtigen, verliert nichts und springt nicht.

Regressionen aus der Durchsicht vom 30.12.2026. Allen gemeinsam ist der Takt: alle
paar Sekunden kommt ein neuer Bestand, und was der Anwender gerade tut, muss das
ueberstehen.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from rich.text import Text
from stille_quelle import StilleQuelle  # pytest legt tests/ in den Suchpfad
from textual.content import Content
from textual.css.query import NoMatches
from textual.widgets import Button, Checkbox, DataTable, Input, Static, TextArea
from textual_widgets import LogPanel

from chatterdome import debatte_ablauf
from chatterdome.debatte_ablauf import Ergebnis
from chatterdome.kern.debatte import Diskussion, Teilnehmer
from chatterdome.kern.diskussionsarchiv import Eintrag
from chatterdome.kern.modelle import Agent, Auftrag, Bestand, Ereignis, Namenspool
from chatterdome.kern.suche import Bilanz
from chatterdome.tui.app import ChatterdomeApp
from chatterdome.tui.screens.bestaetigung_screen import BestaetigungScreen
from chatterdome.tui.screens.rundruf_screen import RundrufErgebnis
from chatterdome.tui.widgets.agenten_kacheln import AgentenKacheln
from chatterdome.tui.widgets.agenten_tabelle import AgentenTabelle
from chatterdome.tui.widgets.diskussion_panel import DiskussionsAuftrag, DiskussionsPanel
from chatterdome.tui.widgets.verlauf_panel import Blase, VerlaufPanel

GIFT = "a [/x] b [@click=app.quit]c"


def _agent(name: str, rechner: str = "TESTHOST", **werte: Any) -> Agent:
    werte.setdefault("session_id", f"s-{name}-{rechner}")
    return Agent(name=name, status="idle", rechner=rechner, **werte)


def _stand(*agenten: Agent) -> Bestand:
    return Bestand(rechner="TESTHOST", zeit="2026-08-12T10:00:00Z", agenten=list(agenten))


def _ausfall() -> Bestand:
    return Bestand(rechner="TESTHOST", zeit="2026-08-12T10:00:00Z", vollstaendig=False,
                   fehler=["Zeitueberschreitung"])


def _app(quelle: StilleQuelle) -> ChatterdomeApp:
    app = ChatterdomeApp(quelle=quelle)
    app._frage_disclaimer = lambda: None  # type: ignore[method-assign]
    app._takt = 3600  # Den Takt geben die Tests vor.
    return app


async def _ruhe(pilot: Any, runden: int = 15) -> None:
    for _ in range(runden):
        await pilot.pause(0.01)


async def _bis(pilot: Any, bedingung: Callable[[], bool], grenze: float = 10.0) -> None:
    """Wartet auf einen Zustand statt auf eine Zeit: die CI ist langsamer als jeder Rechner."""
    ende = time.monotonic() + grenze
    while not bedingung() and time.monotonic() < ende:
        await pilot.pause(0.02)


async def _neu(app: ChatterdomeApp, pilot: Any, bestand: Bestand) -> None:
    app._bestand_uebernehmen(bestand)
    await _ruhe(pilot)


def _meldungen(app: ChatterdomeApp) -> list[str]:
    return [n.message for n in app._notifications]


ABC = ("Anna", "Bert", "Carl")


class TestEmpfaenger:
    async def _carl_mit_entwurf(self, app: ChatterdomeApp, pilot: Any) -> Input:
        await _ruhe(pilot)
        await _neu(app, pilot, _stand(*(_agent(n) for n in ABC)))
        assert app._waehle(_agent("Carl"))
        eingabe = app.query_one("#eingabe", Input)
        eingabe.focus()
        eingabe.value = "Loesche den Ordner"
        await _ruhe(pilot)
        return eingabe

    async def test_verschwundener_empfaenger_wird_nicht_ersetzt(self) -> None:
        quelle = StilleQuelle([_agent(n) for n in ABC])
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            eingabe = await self._carl_mit_entwurf(app, pilot)
            await _neu(app, pilot, _stand(_agent("Anna"), _agent("Bert")))

            assert app._gewaehlt is None
            assert eingabe.value == "Loesche den Ordner"
            assert app.focused is eingabe
            await pilot.press("enter")
            await _ruhe(pilot)
            assert quelle.gesendet == []
            assert "Erst einen Agenten in der Tabelle auswählen" in _meldungen(app)

    async def test_buchstaben_bleiben_im_feld(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Mit gesperrtem Feld waere "n" ein Tastenbefehl und startete einen Agenten.
        app = _app(StilleQuelle([_agent(n) for n in ABC]))
        gestartet: list[int] = []
        monkeypatch.setattr(app, "action_start_agent", lambda: gestartet.append(1))
        async with app.run_test(size=(160, 50)) as pilot:
            eingabe = await self._carl_mit_entwurf(app, pilot)
            await _neu(app, pilot, _stand(_agent("Anna")))
            eingabe.cursor_position = len(eingabe.value)
            await pilot.press("n")
            assert eingabe.value.endswith("n")
            assert gestartet == []

    async def test_rueckkehr_stellt_die_auswahl_wieder_her(self) -> None:
        app = _app(StilleQuelle([_agent(n) for n in ABC]))
        async with app.run_test(size=(160, 50)) as pilot:
            await self._carl_mit_entwurf(app, pilot)
            await _neu(app, pilot, _stand(_agent("Anna")))
            # Derselbe Name, andere Sitzung: das ist nicht Carl von vorhin.
            await _neu(app, pilot, _stand(_agent("Anna"), _agent("Carl", session_id="neu")))
            assert app._gewaehlt is None
            await _neu(app, pilot, _stand(_agent("Anna"), _agent("Carl")))
            assert app._gewaehlt is not None and app._gewaehlt.name == "Carl"

    async def test_pfeiltaste_waehlt_wieder(self) -> None:
        app = _app(StilleQuelle([_agent(n) for n in ABC]))
        async with app.run_test(size=(160, 50)) as pilot:
            await self._carl_mit_entwurf(app, pilot)
            await _neu(app, pilot, _stand(_agent("Anna"), _agent("Bert")))
            app.query_one("#agenten-daten", DataTable).focus()
            await pilot.press("down")
            await _ruhe(pilot)
            assert app._gewaehlt is not None

    async def test_gescheiterte_abfrage_laesst_alles_stehen(self) -> None:
        app = _app(StilleQuelle([_agent(n) for n in ABC]))
        async with app.run_test(size=(160, 50)) as pilot:
            await self._carl_mit_entwurf(app, pilot)
            await _neu(app, pilot, _ausfall())
            assert app._gewaehlt is not None and app._gewaehlt.name == "Carl"
            assert app.query_one("#agenten-daten", DataTable).row_count == 3

    async def test_der_rahmen_nennt_den_empfaenger(self) -> None:
        app = _app(StilleQuelle([_agent(n) for n in ABC]))
        async with app.run_test(size=(160, 50)) as pilot:
            eingabe = await self._carl_mit_entwurf(app, pilot)
            # Gezeichnet, nicht nur gesetzt: ohne Rahmen bliebe der Titel unsichtbar.
            zeile = app.screen._compositor.render_strips()[eingabe.region.y]
            assert "An: Carl" in "".join(s.text for s in zeile)


class TestSenden:
    async def _bereit(self, app: ChatterdomeApp, pilot: Any) -> Input:
        await _ruhe(pilot)
        app._waehle(_agent("Anna"))
        eingabe = app.query_one("#eingabe", Input)
        eingabe.value = "Hallo"
        return eingabe

    async def test_text_bleibt_nach_einem_fehler(self) -> None:
        quelle = StilleQuelle([_agent("Anna")])
        quelle.sende_fehler = "Bus gesperrt"
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            eingabe = await self._bereit(app, pilot)
            app._senden()
            await _ruhe(pilot)
            assert eingabe.value == "Hallo"

    async def test_text_geht_nach_dem_erfolg(self) -> None:
        quelle = StilleQuelle([_agent("Anna")])
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            eingabe = await self._bereit(app, pilot)
            app._senden()
            app._senden()  # Zweites Enter, bevor das Ergebnis da ist.
            await _ruhe(pilot)
            assert eingabe.value == ""
            assert quelle.gesendet == [("Anna", "TESTHOST", "Hallo")]

    async def test_schnellbefehl_ueberschreibt_keinen_entwurf(self) -> None:
        app = _app(StilleQuelle([_agent("Anna")]))
        async with app.run_test(size=(160, 50)) as pilot:
            eingabe = await self._bereit(app, pilot)
            app._schnellbefehl("pause")
            assert eingabe.value == "Hallo"

    async def test_rundruf_ohne_empfang_behaelt_den_text(self) -> None:
        quelle = StilleQuelle([_agent("Anna"), _agent("Bert")])
        quelle.sende_fehler = "Bus gesperrt"
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._rundruf_abgeschickt(RundrufErgebnis("An alle", quelle.stand.agenten))
            await _ruhe(pilot)
            assert app._rundruf_entwurf == "An alle"

    async def test_ohne_namenspool_bleibt_der_operator_geschont(self) -> None:
        quelle = StilleQuelle([_agent("Anna")])
        quelle.pool = Namenspool(fehler="node fehlt")
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            assert app._reserviert == ["Operator"]


class TestDialogZiel:
    async def test_menue_trifft_die_sitzung_unter_der_maus(self) -> None:
        quelle = StilleQuelle([_agent(n) for n in ABC])
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._waehle(_agent("Anna"))
            app._menue_ziel = _agent("Carl")
            app._menue_gewaehlt("stop")
            await _ruhe(pilot)
            assert isinstance(app.screen, BestaetigungScreen)
            assert app.focused is app.screen.query_one("#frage-nein", Button)
            assert str(app.screen.query_one("#frage-ja", Button).label) == "Beenden"
            # Waehrend der Frage kommt ein neuer Stand, die Auswahl wandert.
            await _neu(app, pilot, _stand(_agent("Bert"), _agent("Carl")))
            await pilot.click("#frage-ja")
            await _ruhe(pilot)
            assert quelle.gestoppt == ["Carl"]

    async def test_andere_sitzung_unter_dem_namen_bleibt_unberuehrt(self) -> None:
        quelle = StilleQuelle([_agent("Carl")])
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._stop_fragen(_agent("Carl"))
            await _ruhe(pilot)
            await _neu(app, pilot, _stand(_agent("Carl", session_id="eine-andere")))
            await pilot.click("#frage-ja")
            await _ruhe(pilot)
            assert quelle.gestoppt == []

    def test_eine_gescheiterte_abfrage_beweist_kein_ende(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        quelle = StilleQuelle()
        app = _app(quelle)
        monkeypatch.setattr(ChatterdomeApp, "STERBEFRIST", 0.05)
        quelle.stand = _ausfall()
        assert app._sitzung_verschwunden("s-1") is False
        quelle.stand = _stand()
        assert app._sitzung_verschwunden("s-1") is True


class TestFremdtext:
    async def test_dialog_zeigt_ihn_woertlich(self) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            app.push_screen(BestaetigungScreen(titel="Frage", text=GIFT, aktion="Ja"))
            await _ruhe(pilot)
            assert GIFT in str(app.screen.query_one("#frage-text", Static).render())

    async def test_meldung_zeigt_ihn_woertlich(self) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            app.notify(GIFT)
            await _ruhe(pilot)
            assert [n.markup for n in app._notifications] == [False]

    async def test_archivzeile_mit_klammer(self) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            app._wechsle_reiter("tab-diskussion")
            await _ruhe(pilot)
            eintrag = Eintrag(kennung=1, beginn="2026-09-28T17:12:00", thema=GIFT,
                              teilnehmer=("Anna",), runden=1, ende="", tokens=0)
            app.query_one("#diskussion", DiskussionsPanel).archiv_setzen([eintrag])
            await _ruhe(pilot)
            zellen = app.query_one("#disk-archiv", DataTable).get_row_at(0)
            assert any(isinstance(z, Text) and GIFT in z.plain for z in zellen)

    async def test_haken_der_diskussion(self) -> None:
        app = _app(StilleQuelle([_agent("A[/x]")]))
        async with app.run_test(size=(160, 50)) as pilot:
            app._wechsle_reiter("tab-diskussion")
            await _ruhe(pilot)
            zeile = app.query_one("#diskussion", DiskussionsPanel)._zeilen[0]
            assert isinstance(zeile.beschriftung, Content)
            assert "A[/x]" in zeile.beschriftung.plain


class TestKeinSprung:
    VIELE = tuple(f"Agent{n:02d}" for n in range(60))

    async def test_tabelle_behaelt_den_scrollstand(self) -> None:
        app = _app(StilleQuelle([_agent(n) for n in self.VIELE]))
        async with app.run_test(size=(120, 40)) as pilot:
            await _ruhe(pilot)
            tabelle = app.query_one("#agenten-daten", DataTable)
            tabelle.scroll_to(10, 25, animate=False, force=True)
            await _ruhe(pilot)
            stand = (tabelle.scroll_x, tabelle.scroll_y)
            assert stand[1] > 0
            await _neu(app, pilot, _stand(*(_agent(n, tokens=5) for n in self.VIELE)))
            assert (tabelle.scroll_x, tabelle.scroll_y) == stand
            # Auch wenn eine Zeile dazukommt und neu aufgebaut werden muss.
            await _neu(app, pilot, _stand(*(_agent(n) for n in (*self.VIELE, "Zora"))))
            assert (tabelle.scroll_x, tabelle.scroll_y) == stand

    async def test_kacheln_behalten_den_scrollstand(self) -> None:
        app = _app(StilleQuelle([_agent(n) for n in self.VIELE]))
        async with app.run_test(size=(120, 40)) as pilot:
            await _ruhe(pilot)
            app.query_one("#agenten", AgentenTabelle).ansicht_wechseln()
            await _ruhe(pilot)
            kacheln = app.query_one("#agenten-kacheln", AgentenKacheln)
            kacheln.scroll_to(y=20, animate=False, force=True)
            await _ruhe(pilot)
            assert kacheln.scroll_y == 20
            await _neu(app, pilot, _stand(*(_agent(n) for n in self.VIELE)))
            assert kacheln.scroll_y == 20

    async def test_verlauf_bleibt_beim_lesen_stehen(self) -> None:
        app = _app(StilleQuelle([_agent("Anna")]))
        auftraege = [
            Auftrag(auftrag_id=str(i), zustand="submitted", von="Operator", an="Anna", text="x",
                    verlauf=[Ereignis(art="auftrag", ts="", von="Operator", text=f"Text {i}")])
            for i in range(40)
        ]
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            panel = app.query_one("#verlauf", VerlaufPanel)
            panel.zeigen("Bert", auftraege)
            await _ruhe(pilot)
            assert panel.scroll_y == panel.max_scroll_y > 0
            vorher = list(panel.query(Blase))
            panel.scroll_to(y=3, animate=False, force=True)
            await _ruhe(pilot)
            panel.zeigen("Bert", auftraege)
            await _ruhe(pilot)
            assert panel.scroll_y == 3
            assert list(panel.query(Blase)) == vorher

    async def test_verlauf_nennt_den_fehler(self) -> None:
        quelle = StilleQuelle([_agent("Anna")])
        quelle.verlauf_fehler = "Datenbank gesperrt"
        app = _app(quelle)
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            hinweis = app.query_one("#verlauf .verlauf-hinweis", Static)
            assert "Datenbank gesperrt" in str(hinweis.render())


class TestDiskussionslauf:
    def _auftrag(self) -> DiskussionsAuftrag:
        return DiskussionsAuftrag(diskussion=Diskussion(
            thema="T", teilnehmer=[Teilnehmer("Anna"), Teilnehmer("Bert")]))

    async def test_ausnahme_gibt_den_reiter_wieder_frei(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def kaputt(*_a: Any, **_w: Any) -> Ergebnis:
            raise RuntimeError("Platte voll")

        monkeypatch.setattr(debatte_ablauf, "ausfuehren", kaputt)
        app = _app(StilleQuelle([_agent("Anna"), _agent("Bert")]))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._diskussion_starten(self._auftrag())
            panel = app.query_one("#diskussion", DiskussionsPanel)
            await _bis(pilot, lambda: any("Platte voll" in m for m in _meldungen(app)))
            assert not panel.has_class("laeuft")
            assert app._diskussion_stopp is None
            assert any("Platte voll" in m for m in _meldungen(app))

    async def test_abbruch_mit_protokoll_nennt_den_pfad(self) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._diskussion_fertig(Ergebnis(
                self._auftrag().diskussion, protokoll=Path("bis-dahin.md"), fehler="Abbruch"))
            await _ruhe(pilot)
            zeilen = "\n".join(app.query_one("#log", LogPanel)._lines)
            assert "bis-dahin.md" in zeilen and "Abbruch" in zeilen

    async def test_beenden_haelt_den_ablauf_an(self, monkeypatch: pytest.MonkeyPatch) -> None:
        gesehen: list[bool] = []
        laeuft, fertig = threading.Event(), threading.Event()

        def langsam(diskussion: Diskussion, _neu: Any, **werte: Any) -> Ergebnis:
            laeuft.set()
            gesehen.append(werte["stopp"].wait(5))
            werte["melden"]("raeume auf")  # Darf nach dem Ende nicht werfen.
            fertig.set()
            return Ergebnis(diskussion)

        monkeypatch.setattr(debatte_ablauf, "ausfuehren", langsam)
        app = _app(StilleQuelle([_agent("Anna"), _agent("Bert")]))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._diskussion_starten(self._auftrag())
            await _bis(pilot, laeuft.is_set)
            assert laeuft.is_set()
            await app.action_quit()
        # Der Ablauf hat einen eigenen Strang, der nach der Oberflaeche endet.
        assert await asyncio.to_thread(fertig.wait, 10)
        assert gesehen == [True]

    async def test_abfrage_nach_dem_abbau_wirft_nicht(self) -> None:
        # In der CI vom 30.12.2026: "No nodes match '#kopf'" beim Beenden.
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            with pytest.raises(NoMatches):
                await asyncio.to_thread(app.call_from_thread, app.query_one, "#gibtsnicht")
            # Mitten im Abbau: der Kopf ist schon weg, der Rest steht noch.
            await app.query("#kopf").remove()
            app._running = False
            assert await asyncio.to_thread(
                app.call_from_thread, app._namen_uebernehmen, Namenspool()) is None

    async def test_gleicher_name_auf_zwei_rechnern_wird_abgelehnt(self) -> None:
        app = _app(StilleQuelle(
            [_agent("Petra"), _agent("Petra", "SENZA"), _agent("Anna", "SENZA")]))
        async with app.run_test(size=(160, 50)) as pilot:
            app._wechsle_reiter("tab-diskussion")
            await _ruhe(pilot)
            panel = app.query_one("#diskussion", DiskussionsPanel)
            panel.query_one("#disk-thema", TextArea).text = "Thema"
            for zeile in panel._zeilen:
                zeile.query_one(Checkbox).value = zeile.agent.name == "Petra"
            await _ruhe(pilot)
            auftrag, grund = panel.auftrag()
            assert auftrag is None and "Petra" in grund
            for zeile in panel._zeilen:
                zeile.query_one(Checkbox).value = (
                    zeile.agent.name == "Anna" or zeile.agent.rechner == "TESTHOST")
            await _ruhe(pilot)
            auftrag, grund = panel.auftrag()
            assert auftrag is not None, grund
            assert {(x.name, x.rechner) for x in auftrag.diskussion.teilnehmer} == {
                ("Petra", ""), ("Anna", "SENZA")}


class TestEinstellungenWirken:
    async def test_neues_intervall_gilt_sofort(self) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            alt = list(app._zeitgeber)
            app._einstellungen_geschlossen({"aktualisierung_sekunden": 42})
            assert app._takt == 42
            assert all(z not in app._zeitgeber for z in alt)
            assert {z._interval for z in app._zeitgeber} == {42}

    async def test_ausgeblendetes_log_bleibt_ausgeblendet(self) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app.action_toggle_log()
            await _ruhe(pilot)
            assert app._einstellungen.laden()["log_sichtbar"] is False
        zweite = _app(StilleQuelle())
        async with zweite.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            assert not zweite.query_one("#log", LogPanel).display
            zweite.action_toggle_log()
            await _ruhe(pilot)
            assert zweite._einstellungen.laden()["log_sichtbar"] is True

    async def test_gesperrte_datei_beendet_nichts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)

            def gesperrt(_aenderungen: dict[str, Any]) -> None:
                raise PermissionError("gesperrt")

            monkeypatch.setattr(app._einstellungen, "speichern", gesperrt)
            app.action_toggle_view()
            await _ruhe(pilot)
            assert any("gesperrt" in m for m in _meldungen(app))

    async def test_ersetzte_datei_wird_gemeldet(self, _eigene_einstellungen: Path) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            _eigene_einstellungen.write_text("{kaputt", encoding="utf-8")
            app.action_toggle_view()
            await _ruhe(pilot)
            assert any("unlesbar" in m for m in _meldungen(app))

    async def test_tabelle_hat_den_startfokus(self) -> None:
        app = _app(StilleQuelle([_agent("Anna")]))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            assert app.focused is not None and app.focused.id == "agenten-daten"

    async def test_verweise_wachsen_nicht_mit(self) -> None:
        app = _app(StilleQuelle())
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            erster = app.link_markup("x", "https://example.com")
            anzahl = len(app._link_registry)
            for _ in range(20):
                assert app.link_markup("x", "https://example.com") == erster
            assert len(app._link_registry) == anzahl

    async def test_index_kommt_bei_jedem_oeffnen_auf_stand(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = _app(StilleQuelle())
        laeufe: list[int] = []

        def gezaehlt(*args: Any, **werte: Any) -> Any:
            # Nur zaehlen. Der echte Lauf laese alle Transkripte dieses Rechners ein.
            laeufe.append(1)
            return Bilanz()

        monkeypatch.setattr(app._suchindex, "aktualisiere", gezaehlt)
        angekommen: list[str | None] = []
        geoeffnet = ChatterdomeApp.on_tabbed_content_tab_activated

        def gemerkt(selbst: ChatterdomeApp, ereignis: Any) -> None:
            geoeffnet(selbst, ereignis)
            angekommen.append(ereignis.pane.id)

        monkeypatch.setattr(ChatterdomeApp, "on_tabbed_content_tab_activated", gemerkt)
        async with app.run_test(size=(160, 50)) as pilot:
            # Je Wechsel auf sein TabActivated warten: unter Last kommt es spaeter als
            # die erste Abfrage, und der Reiter waere schon wieder gewechselt.
            # Auch der Reiter vom Start meldet sich, und zwar erst nach dem Aufbau.
            # Der Fokus auf der Agentenliste holt ihn sonst noch einmal nach vorn.
            await _bis(pilot, lambda: bool(angekommen) and app.focused is not None)
            await _ruhe(pilot)
            for ziel in ("tab-suche", "tab-agenten", "tab-suche"):
                angekommen.clear()
                app._wechsle_reiter(ziel)
                await _bis(pilot, lambda: bool(angekommen) and not app._index_laeuft)
                assert angekommen == [ziel]
            assert len(laeufe) == 2


class TestNiedrigeFenster:
    @pytest.mark.parametrize("hoehe", [20, 24, 28, 30, 36, 50])
    @pytest.mark.parametrize("breite", [80, 100, 160])
    async def test_alles_liegt_im_fenster(self, breite: int, hoehe: int) -> None:
        app = _app(StilleQuelle([_agent(n) for n in ABC]))
        async with app.run_test(size=(breite, hoehe)) as pilot:
            await _ruhe(pilot)
            for kennung in ("#agenten-daten", "#eingabe", "#senden", "#status"):
                lage = app.screen.find_widget(app.query_one(kennung))
                assert lage.region.height > 0 and lage.region.width > 0, kennung
                # visible_region beruecksichtigt auch, was ein Elternteil abschneidet.
                assert lage.visible_region == lage.region, (kennung, lage)
            assert app.screen.max_scroll_y == 0
            for knopf in app.query("#schnellbefehle Button"):
                lage = app.screen.find_widget(knopf)
                assert lage.visible_region == lage.region, (knopf.id, lage)
