"""Ein anderer Rechner, der nicht antwortet, haelt die eigenen Agenten nicht auf."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from stille_quelle import StilleQuelle

from chatterdome.kern.modelle import Agent, Bestand
from chatterdome.tui.app import ChatterdomeApp
from chatterdome.tui.widgets.agenten_tabelle import AgentenTabelle


def _agent(name: str, rechner: str, status: str = "idle") -> Agent:
    return Agent(name=name, status=status, rechner=rechner, session_id=f"s-{name}")


class _Quelle(StilleQuelle):
    """Lokal sofort, mit den anderen Rechnern erst nach der Freigabe."""

    def __init__(self, gesamt: Bestand) -> None:
        super().__init__([_agent("Vega", "TESTHOST")])
        self.frei = threading.Event()
        self.gesamt = gesamt
        self.fragen: list[bool] = []

    def bestand(self, *, mesh: bool = False, tokens: bool = False) -> Bestand:
        self.fragen.append(mesh)
        if not mesh:
            return self.stand
        self.frei.wait(10)
        return self.gesamt


async def _warte(pilot: Any, bedingung: Any) -> None:
    for _ in range(250):
        await pilot.pause(0.02)
        if bedingung():
            return
    raise AssertionError("nicht eingetreten")


def _namen(app: ChatterdomeApp) -> list[str]:
    return sorted(a.name for a in app._bestand.agenten)


def _app(quelle: _Quelle, monkeypatch: pytest.MonkeyPatch) -> tuple[ChatterdomeApp, list[str]]:
    app = ChatterdomeApp(quelle=quelle)
    meldungen: list[str] = []
    monkeypatch.setattr(app, "_frage_disclaimer", lambda: None)
    monkeypatch.setattr(app, "notify", lambda text, **_: meldungen.append(str(text)))
    return app, meldungen


async def test_eigene_agenten_stehen_da_bevor_die_anderen_antworten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quelle = _Quelle(Bestand(rechner="TESTHOST", zeit="2026-08-12T10:00:01Z", agenten=[
        _agent("Vega", "TESTHOST"), _agent("Rigel", "FERN", "waiting")]))
    app, meldungen = _app(quelle, monkeypatch)
    try:
        async with app.run_test(size=(140, 45)) as pilot:
            await _warte(pilot, lambda: _namen(app) == ["Vega"])
            assert app.query_one("#agenten", AgentenTabelle).display
            assert not quelle.frei.is_set()
            quelle.frei.set()
            await _warte(pilot, lambda: _namen(app) == ["Rigel", "Vega"])
            assert meldungen == [], "Rigel wartete schon beim Start"
            app.aktualisieren()
            await _warte(pilot, lambda: len(quelle.fragen) == 3)
            assert quelle.fragen == [False, True, True], "der Vorlauf gilt nur dem Start"
    finally:
        quelle.frei.set()


async def test_scheitert_die_grosse_abfrage_bleiben_die_eigenen_stehen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quelle = _Quelle(Bestand(
        rechner="TESTHOST", zeit="", fehler=["Zeitueberschreitung"], vollstaendig=False))
    quelle.frei.set()
    app, _ = _app(quelle, monkeypatch)
    async with app.run_test(size=(140, 45)) as pilot:
        await _warte(pilot, lambda: app._letzte_fehler == ["Zeitueberschreitung"])
        assert _namen(app) == ["Vega"]
