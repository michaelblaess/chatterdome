"""Neue Sitzung per Rechtsklick, normal und im Roast Mode."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from stille_quelle import StilleQuelle
from textual.widgets import Input
from textual_widgets import ContextMenuScreen

from chatterdome import i18n
from chatterdome.kern import eigenleben
from chatterdome.kern.einstellungen import Einstellungen
from chatterdome.kern.modelle import Agent
from chatterdome.tui import app as app_modul
from chatterdome.tui import starter
from chatterdome.tui.app import ChatterdomeApp, _nur_hier
from chatterdome.tui.widgets.agenten_kacheln import AgentenKachel
from chatterdome.tui.widgets.agenten_tabelle import AgentenTabelle


def _agent(**mehr: Any) -> Agent:
    werte: dict[str, Any] = {
        "name": "Vega", "status": "idle", "rechner": "TESTHOST", "session_id": "s1",
        "letzte_zeit": datetime.now(UTC).isoformat()}
    return Agent(**(werte | mehr))


def _app(agent: Agent | None = None, quelle: StilleQuelle | None = None) -> ChatterdomeApp:
    app = ChatterdomeApp(quelle=quelle or StilleQuelle([agent or _agent()]))
    app._frage_disclaimer = lambda: None  # type: ignore[method-assign]
    return app


@pytest.fixture
def starts(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    gerufen: list[dict[str, Any]] = []

    def merken(name: str = "", **mehr: Any) -> str:
        gerufen.append(mehr)
        return ""

    monkeypatch.setattr(starter, "starte_lokal", merken)
    return gerufen


async def _warte(pilot: Any, bedingung: Any) -> None:
    for _ in range(200):
        await pilot.pause(0.02)
        if bedingung():
            return
    raise AssertionError("nicht eingetreten")


@pytest.fixture
def zuegig(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_modul, "NEUE_TAKT", 0.05)


async def test_neue_sitzung_im_ordner_des_agenten(
    starts: list[dict[str, Any]], tmp_path: Path
) -> None:
    app = _app(_agent())
    async with app.run_test(size=(140, 45)) as pilot:
        app._menue_ziel = _agent(cwd=str(tmp_path))
        app._menue_gewaehlt("neue_sitzung")
        await _warte(pilot, lambda: bool(starts))
        assert starts[0]["verzeichnis"] == str(tmp_path)
        assert starts[0]["claude_argumente"][0] == "--session-id"
        assert starts[0]["im_hintergrund"] is True
        assert app._eigenleben == []


async def test_roast_text_kommt_sichtbar_in_die_neue_sitzung(
    starts: list[dict[str, Any]], tmp_path: Path, zuegig: None
) -> None:
    quelle = StilleQuelle([_agent()])
    app = _app(quelle=quelle)
    async with app.run_test(size=(140, 45)) as pilot:
        app._menue_ziel = _agent(cwd=str(tmp_path))
        app._menue_gewaehlt("neue_roast_sitzung")
        await _warte(pilot, lambda: bool(app._erwartet))
        schalter, sitzung = starts[0]["claude_argumente"]
        assert schalter == "--session-id"
        await pilot.pause(0.2)
        assert quelle.gesendet == [], "die Sitzung ist noch nicht da"

        quelle.stand = replace(quelle.stand, agenten=[
            _agent(), _agent(name="Neri", session_id=sitzung)])
        await _warte(pilot, lambda: app._eigenleben == [sitzung])
        name, _, text = quelle.gesendet[0]
        assert (name, text) == ("Neri", eigenleben.auftrag(True, "de"))
        assert len(quelle.gesendet) == 1
        assert Einstellungen().laden()["eigenleben"] == [sitzung]


@pytest.mark.parametrize("getippt", ["", "halber Auftrag"])
async def test_neue_sitzung_wird_hervorgehoben(
    starts: list[dict[str, Any]], zuegig: None, monkeypatch: pytest.MonkeyPatch, getippt: str
) -> None:
    monkeypatch.setattr(app_modul, "NEU_DAUER", 1.0)
    quelle = StilleQuelle([_agent()])
    app = _app(quelle=quelle)
    async with app.run_test(size=(140, 45)) as pilot:
        tabelle = app.query_one("#agenten", AgentenTabelle)
        await _warte(pilot, lambda: bool(tabelle._sichtbar))
        if not tabelle.query_one("#agenten-kacheln").display:
            app.action_toggle_view()
        app.query_one("#eingabe", Input).value = getippt
        app.action_start_agent()
        await _warte(pilot, lambda: bool(app._erwartet))
        sitzung = starts[0]["claude_argumente"][1]
        # Ohne Namen ist der SessionStart-Hook noch nicht durch.
        quelle.stand = replace(quelle.stand, agenten=[
            _agent(), _agent(name="", session_id=sitzung)])
        await pilot.pause(0.3)
        assert not app._neue
        quelle.stand = replace(quelle.stand, agenten=[
            _agent(), _agent(name="Neri", session_id=sitzung)])
        await _warte(pilot, lambda: bool(app.query("AgentenKachel.neu")))
        kachel = app.query_one("AgentenKachel.neu", AgentenKachel)
        assert (kachel.agent.name, kachel.border_title) == ("Neri", "neu")
        gewaehlt = tabelle.markierter
        assert gewaehlt is not None
        assert gewaehlt.name == ("Vega" if getippt else "Neri")
        assert quelle.gesendet == []
        await _warte(pilot, lambda: not app.query("AgentenKachel.neu"))


async def test_stumme_sitzung_wird_gemeldet(
    starts: list[dict[str, Any]], zuegig: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_modul, "NEUE_FRIST", 0.1)
    app = _app(_agent())
    async with app.run_test(size=(140, 45)) as pilot:
        app.action_start_agent()
        await _warte(pilot, lambda: any(e.gemeldet for e in app._erwartet.values()))
        await pilot.pause(0.3)
        stumm = i18n.t("notify.session_silent")
        assert [n.message for n in app._notifications].count(stumm) == 1


async def test_verschwundener_ordner_startet_nichts(
    starts: list[dict[str, Any]], tmp_path: Path
) -> None:
    app = _app(_agent())
    async with app.run_test(size=(140, 45)):
        app._menue_ziel = _agent(cwd=str(tmp_path / "weg"))
        app._menue_gewaehlt("neue_roast_sitzung")
        assert starts == []
        assert app._eigenleben == []


async def test_fehlstart_wird_nicht_gemerkt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(starter, "starte_lokal", lambda *_, **__: "kein Terminal")
    app = _app(_agent())
    async with app.run_test(size=(140, 45)) as pilot:
        app._sitzung_starten(roast=True)
        await _warte(pilot, lambda: any(
            n.message == "kein Terminal" for n in app._notifications))
        assert app._erwartet == {}
        assert app._eigenleben == []


@pytest.mark.parametrize("kacheln", [False, True])
async def test_rechtsklick_auf_freie_flaeche(
    starts: list[dict[str, Any]], kacheln: bool
) -> None:
    app = _app(_agent())
    async with app.run_test(size=(140, 45)) as pilot:
        tabelle = app.query_one("#agenten", AgentenTabelle)
        await _warte(pilot, lambda: bool(tabelle._sichtbar))
        if tabelle.query_one("#agenten-kacheln").display != kacheln:
            app.action_toggle_view()
        ziel = tabelle.query_one("#agenten-kacheln" if kacheln else "#agenten-daten")
        await _warte(pilot, lambda: ziel.size.height > 0)
        await pilot.click(ziel, offset=(5, 13), button=3)
        await _warte(pilot, lambda: isinstance(app.screen, ContextMenuScreen))
        await pilot.press("down", "enter")
        await _warte(pilot, lambda: bool(starts))
        assert starts[0]["verzeichnis"] == ""
        await _warte(pilot, lambda: any(e.roast for e in app._erwartet.values()))


async def test_rechtsklick_auf_agent_zeigt_sein_menue() -> None:
    app = _app(_agent())
    async with app.run_test(size=(140, 45)) as pilot:
        tabelle = app.query_one("#agenten", AgentenTabelle)
        await _warte(pilot, lambda: bool(tabelle._sichtbar))
        if tabelle.query_one("#agenten-kacheln").display:
            app.action_toggle_view()
            await pilot.pause()
        await pilot.click("#agenten-daten", offset=(5, 1), button=3)
        await _warte(pilot, lambda: isinstance(app.screen, ContextMenuScreen))
        assert app._menue_ziel is not None
        assert len(app.screen_stack) == 2, "nicht zusaetzlich das Menue der freien Flaeche"


@pytest.mark.parametrize("sprache", ["de", "en"])
def test_grund_passt_ins_menue(sprache: str) -> None:
    """Bei fernen Agenten haengt der Grund an der Beschriftung, das Menue kuerzt ab 50 Zeichen."""
    i18n.load_locale(sprache)
    for schluessel in ("menu.new_here", "menu.new_wit_here"):
        assert len(_nur_hier(i18n.t(schluessel), False)) <= ContextMenuScreen._MAX_LABEL_WIDTH
