"""Eigenleben: Regeltext, Merkliste und der Schalter im Kontextmenue."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from stille_quelle import StilleQuelle

from chatterdome.kern import eigenleben
from chatterdome.kern.einstellungen import Einstellungen
from chatterdome.kern.modelle import Agent
from chatterdome.tui.app import ChatterdomeApp


@pytest.mark.parametrize("sprache", ["de", "en"])
def test_beide_sprachen_und_kein_slash_am_anfang(sprache: str) -> None:
    an, aus = eigenleben.auftrag(True, sprache), eigenleben.auftrag(False, sprache)
    assert an != aus
    assert not an.startswith("/") and not aus.startswith("/")
    assert len(an.encode()) < 4000, "geht als eine Busnachricht hinaus"


def test_unbekannte_sprache_bekommt_englisch() -> None:
    assert eigenleben.auftrag(True, "fr").startswith(eigenleben.EIN["en"])


def test_merkliste() -> None:
    assert eigenleben.umgeschaltet(["a"], "b", True) == ["a", "b"]
    assert eigenleben.umgeschaltet(["a", "b"], "a", True) == ["b", "a"]
    assert eigenleben.umgeschaltet(["a", "b"], "a", False) == ["b"]
    voll = [str(i) for i in range(eigenleben.GEMERKT_HOECHSTENS)]
    assert len(eigenleben.umgeschaltet(voll, "neu", True)) == len(voll)
    assert eigenleben.gemerkt(["a", 3, "", None]) == ["a"]
    assert eigenleben.gemerkt("kaputt") == []


def _agent(**mehr: Any) -> Agent:
    werte: dict[str, Any] = {
        "name": "Vega", "status": "idle", "rechner": "TESTHOST", "session_id": "s1",
        "letzte_zeit": datetime.now(UTC).isoformat()}
    return Agent(**(werte | mehr))


class _Quelle(StilleQuelle):
    def senden(self, an: str, text: str, *, topic: str = "", quittung: bool = False,
               host: str = "", von: str = "") -> str:
        self.gesendet.append((an, host, text))
        return self.sende_fehler


def _app(quelle: _Quelle) -> ChatterdomeApp:
    app = ChatterdomeApp(quelle=quelle)
    app._frage_disclaimer = lambda: None  # type: ignore[method-assign]
    return app


async def _warte(pilot: Any, bedingung: Any) -> None:
    for _ in range(200):
        await pilot.pause(0.02)
        if bedingung():
            return
    raise AssertionError("nicht eingetreten")


async def test_schalter_schickt_regeln_und_merkt_sich_den_stand() -> None:
    quelle = _Quelle([_agent()])
    app = _app(quelle)
    async with app.run_test(size=(140, 45)) as pilot:
        app._menue_ziel = _agent()
        app._menue_gewaehlt("eigenleben")
        await _warte(pilot, lambda: app._eigenleben == ["s1"])
        assert quelle.gesendet == [("Vega", "TESTHOST", eigenleben.auftrag(True, "de"))]
        assert Einstellungen().laden()["eigenleben"] == ["s1"]
        app._menue_gewaehlt("eigenleben")
        await _warte(pilot, lambda: app._eigenleben == [])
        assert quelle.gesendet[1][2] == eigenleben.AUS["de"]


async def test_was_nicht_ankommt_gilt_nicht_als_eingeschaltet() -> None:
    quelle = _Quelle([_agent()])
    quelle.sende_fehler = "nicht erreichbar"
    app = _app(quelle)
    async with app.run_test(size=(140, 45)) as pilot:
        app._menue_ziel = _agent()
        app._menue_gewaehlt("eigenleben")
        await _warte(pilot, lambda: quelle.gesendet and not app._unterwegs)
        assert app._eigenleben == []
