"""Roast Mode: Kennzeichen am Agenten, Farbe im Menue und der Text in den Einstellungen."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from rich.text import Text
from stille_quelle import StilleQuelle
from textual.widgets import Checkbox, DataTable, OptionList, TabbedContent, TextArea

from chatterdome.kern import eigenleben
from chatterdome.kern.einstellungen import Einstellungen
from chatterdome.kern.hinweise import VERWAIST, Hinweis
from chatterdome.kern.modelle import Agent
from chatterdome.tui.app import ChatterdomeApp
from chatterdome.tui.screens.einstellungen_screen import EinstellungenScreen
from chatterdome.tui.widgets import roboter
from chatterdome.tui.widgets.agenten_anzeige import ROAST_FARBE
from chatterdome.tui.widgets.agenten_kacheln import AgentenKachel
from chatterdome.tui.widgets.agenten_tabelle import AgentenTabelle
from chatterdome.tui.widgets.farbmenue import FarbMenue
from chatterdome.tui.widgets.roboter import Gesicht


def _agent(name: str = "Vega", sitzung: str = "s1") -> Agent:
    return Agent(name=name, status="idle", rechner="TESTHOST", session_id=sitzung,
                 letzte_zeit=datetime.now(UTC).isoformat())


def _app(*agenten: Agent) -> ChatterdomeApp:
    app = ChatterdomeApp(quelle=StilleQuelle(list(agenten)))
    app._frage_disclaimer = lambda: None  # type: ignore[method-assign]
    return app


async def _warte(pilot: Any, bedingung: Any) -> None:
    for _ in range(200):
        await pilot.pause(0.02)
        if bedingung():
            return
    raise AssertionError("nicht eingetreten")


def _farben(zeilen: list[Text]) -> str:
    return " ".join(str(s.style) for z in zeilen for s in z.spans)


# Je Kopfform ein Name, siehe ``roboter.kopf_nummer``.
@pytest.mark.parametrize("name", ["Agatha", "Benedikt", "Patrick", "Klara", "Operator"])
def test_zunge_nur_bei_wachen_im_roast_mode(name: str) -> None:
    for gesicht in Gesicht:
        brav = roboter.zeichne(name, gesicht, "#2ecc71", blick=1)
        roast = roboter.zeichne(name, gesicht, "#2ecc71", blick=1, roast=True)
        zunge = gesicht not in (Gesicht.SCHLAEFT, Gesicht.AUS)
        assert (ROAST_FARBE in _farben(roast)) is zunge
        assert ROAST_FARBE not in _farben(brav)
        assert {len(z.plain) for z in roast} == {roboter.BREITE}


async def test_kennzeichen_in_kachel_und_tabelle() -> None:
    Einstellungen().speichern({"eigenleben": ["s1"]})
    app = _app(_agent(), _agent("Agnes", "s2"))
    async with app.run_test(size=(160, 45)) as pilot:
        await _warte(pilot, lambda: len(app.query(AgentenKachel)) == 2)
        titel = {k.agent.name: str(k.border_title or "") for k in app.query(AgentenKachel)}
        assert titel == {"Vega": "roast", "Agnes": ""}
        tabelle = app.query_one("#agenten-daten", DataTable)
        namen = {str(tabelle.get_row_at(i)[1]) for i in range(2)}
        assert namen == {"Vega roast", "Agnes"}
        app._roast_merken("s1", False)
        assert not any(k.border_title for k in app.query(AgentenKachel))
        assert "Vega roast" not in {str(tabelle.get_row_at(i)[1]) for i in range(2)}


@pytest.mark.parametrize("an", [False, True])
async def test_menue_hebt_den_eintrag_hervor(an: bool) -> None:
    Einstellungen().speichern({"eigenleben": ["s1"] if an else []})
    app = _app(_agent())
    async with app.run_test(size=(160, 45)) as pilot:
        await _warte(pilot, lambda: bool(app._bestand.agenten))
        app.on_agenten_tabelle_menue_gewuenscht(
            AgentenTabelle.MenueGewuenscht(app._bestand.agenten[0], (5, 5)))
        await _warte(pilot, lambda: isinstance(app.screen, FarbMenue)
                     and bool(app.screen.query(OptionList)))
        await pilot.pause()
        liste = app.screen.query_one(OptionList)
        prompt = liste.get_option("eigenleben").prompt
        assert isinstance(prompt, Text)
        assert (f"on {ROAST_FARBE}" in _farben([prompt])) is an
        assert ROAST_FARBE in _farben([prompt])
        anderer = liste.get_option("details").prompt
        assert isinstance(anderer, Text) and ROAST_FARBE not in _farben([anderer])


def test_eigener_text_ersetzt_die_vorgabe(tmp_path: Path) -> None:
    assert eigenleben.auftrag(True, "de", " Sei knurrig. ") == (
        f"Sei knurrig.\n\n{eigenleben.QUITTUNG['de']}")
    datei = Path(eigenleben.startargumente("de", tmp_path, "Sei knurrig.")[1])
    assert datei.read_text(encoding="utf-8") == "Sei knurrig.\n"
    # Nur eine echte Abweichung wird gespeichert, sonst friert die Vorgabe ein.
    assert eigenleben.abweichung(f"{eigenleben.EIN['de']}\n", "de") == ""
    assert eigenleben.abweichung("  ", "de") == ""
    assert eigenleben.abweichung("Sei knurrig.", "de") == "Sei knurrig."


async def test_text_in_den_einstellungen_pflegen() -> None:
    app = _app(_agent())
    async with app.run_test(size=(160, 45)) as pilot:
        app.action_show_settings()
        await _warte(pilot, lambda: bool(app.screen.query("#set-roast-text")))
        feld = app.screen.query_one("#set-roast-text", TextArea)
        assert feld.text == eigenleben.EIN["de"]
        feld.text = "Sei knurrig."
        await pilot.press("ctrl+s")
        await _warte(pilot, lambda: not isinstance(app.screen, EinstellungenScreen))
        assert app._eigener_ton() == "Sei knurrig."

        app.action_show_settings()
        await _warte(pilot, lambda: bool(app.screen.query("#set-roast-text")))
        screen = app.screen
        assert isinstance(screen, EinstellungenScreen)
        assert screen.query_one("#set-roast-text", TextArea).text == "Sei knurrig."
        screen._ton_zuruecksetzen()
        await pilot.press("ctrl+s")
        await _warte(pilot, lambda: not isinstance(app.screen, EinstellungenScreen))
        assert app._eigener_ton() == ""


async def test_hinweismenue_fuehrt_zu_allen_regeln() -> None:
    app = _app(_agent())
    async with app.run_test(size=(160, 45)) as pilot:
        app._hinweis_ziel = Hinweis(VERWAIST, [_agent()])
        app._hinweis_menue_gewaehlt("einstellungen")
        await _warte(pilot, lambda: isinstance(app.screen, EinstellungenScreen)
                     and bool(app.screen.query("#set-hinweis-verwaist")))
        await pilot.pause()
        assert app.screen.query_one(TabbedContent).active == "tab-hinweise"
        assert app.screen.query_one("#set-hinweis-verwaist", Checkbox).region.area > 0
