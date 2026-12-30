"""Wartende Sitzungen, Bescheid bei Fertig, Abo-Grenzen, geteilte Ordner, Gedaechtniswahl."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from stille_quelle import StilleQuelle  # pytest legt tests/ in den Suchpfad
from textual.widgets import DataTable, Select

from chatterdome import i18n
from chatterdome.kern import meldung
from chatterdome.kern.gedaechtnis import Gedaechtnisort
from chatterdome.kern.modelle import Agent, Bestand, Limits, kennung
from chatterdome.tui import app as app_modul
from chatterdome.tui.app import ChatterdomeApp
from chatterdome.tui.widgets.agenten_anzeige import _wartetext
from chatterdome.tui.widgets.agenten_kacheln import AgentenKachel
from chatterdome.tui.widgets.agenten_tabelle import AgentenTabelle
from chatterdome.tui.widgets.kopf_panel import KopfPanel
from chatterdome.tui.widgets.notizen_tabelle import NotizenTabelle


def _agent(name: str, status: str = "idle", rechner: str = "TESTHOST", **werte: Any) -> Agent:
    werte.setdefault("session_id", f"s-{name}-{rechner}")
    return Agent(name=name, status=status, rechner=rechner, **werte)


def _wartend(name: str, grund: str = "permission prompt", **werte: Any) -> Agent:
    return _agent(name, "waiting", wartet_auf=grund, **werte)


def _stand(*agenten: Agent, **werte: Any) -> Bestand:
    return Bestand(rechner="TESTHOST", zeit="2026-08-12T10:00:00Z", agenten=list(agenten), **werte)


def _app(*agenten: Agent) -> ChatterdomeApp:
    app = ChatterdomeApp(quelle=StilleQuelle(list(agenten)))
    app._frage_disclaimer = lambda: None  # type: ignore[method-assign]
    app._takt = 3600
    return app


async def _ruhe(pilot: Any, runden: int = 15) -> None:
    for _ in range(runden):
        await pilot.pause(0.01)


async def _neu(app: ChatterdomeApp, pilot: Any, bestand: Bestand) -> None:
    app._bestand_uebernehmen(bestand)
    await _ruhe(pilot)


def _meldungen(app: ChatterdomeApp) -> list[str]:
    return [n.message for n in app._notifications]


def _spalte(app: ChatterdomeApp, nummer: int) -> list[str]:
    tabelle = app.query_one("#agenten-daten", DataTable)
    return [str(tabelle.get_row_at(i)[nummer]) for i in range(tabelle.row_count)]


class TestWartetext:
    @pytest.mark.parametrize(("grund", "erwartet"), [
        ("permission prompt", "wartet: Freigabe"),
        ("input needed", "wartet: Rückfrage"),
        ("etwas ganz Neues", "wartet: etwas ganz Neues"),
        ("", "wartet"),
    ])
    def test_grund(self, grund: str, erwartet: str) -> None:
        assert _wartetext(_wartend("Anna", grund)) == erwartet

    def test_englisch(self) -> None:
        i18n.load_locale("en")
        assert _wartetext(_wartend("Anna")) == "waiting: permission"

    def test_wer_arbeitet_wartet_nicht(self) -> None:
        assert _wartetext(_agent("Anna", "busy")) == ""


class TestWartendeInDerListe:
    async def test_oben_mit_grund_und_zahl_im_kopf(self) -> None:
        app = _app(_agent("Anna", post=9), _agent("Bert"), _wartend("Carl"))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            assert _spalte(app, 1)[0].startswith("Carl")
            assert "wartet: Freigabe" in _spalte(app, AgentenTabelle._AUFGABEN_SPALTE)[0]
            assert "1 wartend" in str(app.query_one("#kopf", KopfPanel).border_title)

    async def test_eigene_sortierung_geht_vor(self) -> None:
        app = _app(_agent("Anna"), _wartend("Carl"))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            tabelle = app.query_one("#agenten-daten", DataTable)
            await pilot.click("#agenten-daten", offset=(7, 0))
            await _ruhe(pilot)
            assert "▲" in str(tabelle.ordered_columns[1].label)
            assert _spalte(app, 1)[0].startswith("Anna")

    async def test_kachel_nennt_den_grund(self) -> None:
        app = _app(_wartend("Carl"))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app.query_one("#agenten", AgentenTabelle).ansicht_wechseln()
            await _ruhe(pilot)
            kachel = app.query_one(AgentenKachel)
            assert kachel.has_class("wartet")
            assert "wartet: Freigabe" in str(kachel.render())

    async def test_meldung_nur_beim_uebergang(self) -> None:
        app = _app(_wartend("Anna"), _agent("Bert", "busy"))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            # Was beim Start schon wartet, steht oben in der Liste, das genuegt.
            assert _meldungen(app) == []
            for _ in range(3):
                await _neu(app, pilot, _stand(_wartend("Anna"), _wartend("Bert")))
            assert _meldungen(app) == ["Bert wartet: Freigabe"]
            # Ein Aussetzer der Abfrage ist kein neuer Wartezustand.
            await _neu(app, pilot, _stand(vollstaendig=False, fehler=["weg"]))
            await _neu(app, pilot, _stand(_wartend("Anna"), _wartend("Bert")))
            assert len(_meldungen(app)) == 1
            await _neu(app, pilot, _stand(_wartend("Anna"), _agent("Bert", "busy")))
            await _neu(app, pilot, _stand(_wartend("Anna"), _wartend("Bert")))
            assert len(_meldungen(app)) == 2

    async def test_taste_springt_reihum(self) -> None:
        app = _app(_agent("Anna"), _wartend("Bert"), _agent("Carl"), _wartend("Dora"))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._waehle(_agent("Anna"))
            gewaehlt = []
            for _ in range(3):
                await pilot.press("w")
                await _ruhe(pilot)
                assert app._gewaehlt is not None
                gewaehlt.append(app._gewaehlt.name)
            assert sorted(gewaehlt[:2]) == ["Bert", "Dora"] and gewaehlt[2] == gewaehlt[0]

    async def test_taste_ohne_wartende(self) -> None:
        app = _app(_agent("Anna"))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            await pilot.press("w")
            await _ruhe(pilot)
            assert _meldungen(app) == ["Keine Sitzung wartet auf eine Entscheidung"]


class TestBescheid:
    @pytest.fixture
    def handy(self, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
        gemeldet: list[tuple[str, str]] = []

        def melde(titel: str, text: str) -> str:
            gemeldet.append((titel, text))
            return ""

        monkeypatch.setattr(meldung, "melde", melde)
        return gemeldet

    async def test_einmal_und_ohne_auftragstext(self, handy: list[tuple[str, str]]) -> None:
        fern = _agent("Carl", "busy", "SENZA", aufgabe="geheimer Auftrag", cwd="/srv/geheim")
        app = _app(_agent("Anna"), fern)
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._menue_ziel = fern
            app._menue_gewaehlt("beobachten")
            await _ruhe(pilot)
            assert any("⚑" in name for name in _spalte(app, 1))
            fertig = _agent("Carl", "idle", "SENZA", aufgabe="geheimer Auftrag")
            for _ in range(2):
                await _neu(app, pilot, _stand(_agent("Anna"), fertig))
            assert handy == [("Agent fertig", "Carl@SENZA")]
            assert not any("⚑" in name for name in _spalte(app, 1))
            assert _meldungen(app).count("Carl ist fertig") == 1

    async def test_abschalten(self, handy: list[tuple[str, str]]) -> None:
        carl = _agent("Carl", "busy")
        app = _app(carl)
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._beobachten_umschalten(carl)
            app._beobachten_umschalten(carl)
            await _neu(app, pilot, _stand(_agent("Carl")))
            assert handy == []

    async def test_verschwunden_ist_nicht_fertig(self, handy: list[tuple[str, str]]) -> None:
        carl = _agent("Carl", "busy")
        app = _app(carl)
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            app._beobachten_umschalten(carl)
            await _neu(app, pilot, _stand(vollstaendig=False, fehler=["weg"]))
            assert kennung(carl) in app._beobachtet
            await _neu(app, pilot, _stand())
            assert not app._beobachtet
            assert handy == []
            assert any("läuft nicht mehr" in m for m in _meldungen(app))


class TestGrenzen:
    async def _titel(self, limits: Limits | None) -> tuple[str, str]:
        app = _app()
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            await _neu(app, pilot, _stand(limits=limits))
            kopf = app.query_one("#kopf", KopfPanel)
            return str(kopf.border_title or ""), str(kopf.tooltip or "")

    async def test_beide_fenster_mit_ruecksetzzeit(self) -> None:
        bis = int(time.time()) + 3600
        titel, hinweis = await self._titel(Limits(42, bis, 63.4, bis, "2026-08-12T10:00:00Z"))
        assert "5 h 42 %" in titel and "7 Tage 63 %" in titel
        # Ortszeit, nicht UTC.
        assert time.strftime("%H:%M", time.localtime(bis)) in hinweis

    async def test_abgelaufenes_fenster_verschwindet(self) -> None:
        jetzt = int(time.time())
        titel, _ = await self._titel(Limits(42, jetzt - 1, 63, jetzt + 3600, ""))
        assert "5 h" not in titel and "63 %" in titel

    async def test_ohne_daten_steht_nichts(self) -> None:
        assert await self._titel(None) == ("", "")


class TestGeteilterOrdner:
    async def test_zeichen_und_namen(self) -> None:
        app = _app(_agent("Anna", cwd="C:\\Repos\\x"), _agent("Bert", cwd="c:/repos/x"),
                   _agent("Carl", cwd="C:\\Repos\\y"))
        async with app.run_test(size=(160, 50)) as pilot:
            await _ruhe(pilot)
            ordner = dict(zip(_spalte(app, 1), _spalte(app, AgentenTabelle._ORDNER_SPALTE),
                              strict=True))
            assert ordner["Anna"].startswith("⧉") and ordner["Bert"].startswith("⧉")
            assert not ordner["Carl"].startswith("⧉")


class TestGedaechtniswahl:
    @pytest.fixture
    def orte(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Gedaechtnisort]:
        liste = []
        for name in ("memory", "memory-zwei", "eigen"):
            ordner = tmp_path / name
            ordner.mkdir()
            (ordner / "MEMORY.md").write_text(f"- [{name}]({name}.md)\n", encoding="utf-8")
            (ordner / f"{name}.md").write_text(f"---\nname: {name}\n---\nText\n", encoding="utf-8")
            liste.append(Gedaechtnisort(name=name, pfad=ordner))
        monkeypatch.setattr(app_modul, "gedaechtnis_orte", lambda: liste[:2])
        return liste

    async def _geladen(self, app: ChatterdomeApp, pilot: Any, pfad: Path) -> None:
        for _ in range(200):
            await pilot.pause(0.02)
            if app._gedaechtnis is not None and Path(app._gedaechtnis.verzeichnis) == pfad:
                await _ruhe(pilot)
                return
        raise AssertionError(f"{pfad} wurde nicht geladen")

    async def test_auswahl_wechselt_den_bestand(self, orte: list[Gedaechtnisort]) -> None:
        app = _app()
        async with app.run_test(size=(160, 50)) as pilot:
            app._wechsle_reiter("tab-gedaechtnis")
            await self._geladen(app, pilot, orte[0].pfad)
            feld = app.query_one("#notizen", NotizenTabelle).query_one("#notizen-ort", Select)
            assert feld.display and feld.value == str(orte[0].pfad)
            feld.value = str(orte[1].pfad)
            await self._geladen(app, pilot, orte[1].pfad)
            assert app._gedaechtnis is not None
            assert [n.name for n in app._gedaechtnis.notizen] == ["memory-zwei"]

    async def test_einstellung_hat_vorrang(self, orte: list[Gedaechtnisort]) -> None:
        app = _app()
        app._einstellungen.speichern({"gedaechtnis_pfad": str(orte[2].pfad)})
        async with app.run_test(size=(160, 50)) as pilot:
            app._wechsle_reiter("tab-gedaechtnis")
            await self._geladen(app, pilot, orte[2].pfad)
            feld = app.query_one("#notizen", NotizenTabelle).query_one("#notizen-ort", Select)
            assert feld.value == str(orte[2].pfad)
