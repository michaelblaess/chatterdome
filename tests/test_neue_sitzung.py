"""Neue Sitzung per Rechtsklick, normal und im Roast Mode."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from stille_quelle import StilleQuelle
from textual_widgets import ContextMenuScreen

from chatterdome import i18n
from chatterdome.kern import eigenleben
from chatterdome.kern.einstellungen import Einstellungen
from chatterdome.kern.modelle import Agent
from chatterdome.tui import starter
from chatterdome.tui.app import ChatterdomeApp, _nur_hier
from chatterdome.tui.widgets.agenten_tabelle import AgentenTabelle


def _agent(**mehr: Any) -> Agent:
    werte: dict[str, Any] = {
        "name": "Vega", "status": "idle", "rechner": "TESTHOST", "session_id": "s1",
        "letzte_zeit": datetime.now(UTC).isoformat()}
    return Agent(**(werte | mehr))


def _app(agent: Agent) -> ChatterdomeApp:
    app = ChatterdomeApp(quelle=StilleQuelle([agent]))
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


async def test_neue_sitzung_im_ordner_des_agenten(
    starts: list[dict[str, Any]], tmp_path: Path
) -> None:
    app = _app(_agent())
    async with app.run_test(size=(140, 45)):
        app._menue_ziel = _agent(cwd=str(tmp_path))
        app._menue_gewaehlt("neue_sitzung")
        assert starts[0]["verzeichnis"] == str(tmp_path)
        assert starts[0]["claude_argumente"] == []
        assert app._eigenleben == []


async def test_roast_sitzung_kennt_die_regeln_ab_dem_start(
    starts: list[dict[str, Any]], tmp_path: Path
) -> None:
    app = _app(_agent())
    async with app.run_test(size=(140, 45)):
        app._menue_ziel = _agent(cwd=str(tmp_path))
        app._menue_gewaehlt("neue_roast_sitzung")
        kennung_schalter, sitzung, datei_schalter, datei = starts[0]["claude_argumente"]
        assert (kennung_schalter, datei_schalter) == (
            "--session-id", "--append-system-prompt-file")
        text = Path(datei).read_text(encoding="utf-8")
        assert text.startswith("Roast Mode an") and "Quittiere" not in text
        assert app._eigenleben == [sitzung], "das Menue bietet sonst nicht das Abschalten an"
        assert Einstellungen().laden()["eigenleben"] == [sitzung]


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
    async with app.run_test(size=(140, 45)):
        app._sitzung_starten(roast=True)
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
        assert "--append-system-prompt-file" in starts[0]["claude_argumente"]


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


def test_neustart_behaelt_den_ton(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    befehle: list[list[str]] = []

    def merken(befehl: list[str], *_: object) -> str:
        befehle.append(befehl)
        return ""

    monkeypatch.setattr(starter, "_oeffne", merken)
    argumente = eigenleben.startargumente("de", tmp_path)
    starter.starte_resume("s1", claude_argumente=argumente)
    assert befehle[0][1:] == ["--resume", "s1", *argumente]


@pytest.mark.parametrize("sprache", ["de", "en"])
def test_grund_passt_ins_menue(sprache: str) -> None:
    """Bei fernen Agenten haengt der Grund an der Beschriftung, das Menue kuerzt ab 50 Zeichen."""
    i18n.load_locale(sprache)
    for schluessel in ("menu.new_here", "menu.new_wit_here"):
        assert len(_nur_hier(i18n.t(schluessel), False)) <= ContextMenuScreen._MAX_LABEL_WIDTH
