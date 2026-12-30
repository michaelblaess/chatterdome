"""Hinweise: Regeln, Reihenfolge, Ausblenden und Bedienung."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from stille_quelle import StilleQuelle
from textual.widgets import Checkbox, Input

from chatterdome.i18n import load_locale
from chatterdome.kern.einstellungen import Einstellungen
from chatterdome.kern.hinweise import (
    KONTEXT,
    KONTEXT_GROSS,
    LIMIT,
    ORDNER,
    VERWAIST,
    WARTET,
    WISSEN,
    finde_hinweise,
)
from chatterdome.kern.modelle import Agent, Bestand, Limits
from chatterdome.kern.sicherung import Ungesichert
from chatterdome.tui.app import ChatterdomeApp
from chatterdome.tui.widgets.hinweis_panel import HinweisPanel, HinweisZeile, hinweistext

JETZT = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def _a(name: str, status: str = "idle", *, minuten: float = 1, jetzt: datetime = JETZT,
       **mehr: Any) -> Agent:
    zeit = (jetzt - timedelta(minutes=minuten)).isoformat().replace("+00:00", "Z")
    werte: dict[str, Any] = {"rechner": "PC", "session_id": f"s-{name}", "letzte_zeit": zeit}
    return Agent(name=name, status=status, **(werte | mehr))


def _b(*agenten: Agent, limits: Limits | None = None) -> Bestand:
    return Bestand(rechner="PC", zeit="x", agenten=list(agenten), limits=limits)


def _regeln(bestand: Bestand, **mehr: Any) -> list[str]:
    return [h.regel for h in finde_hinweise(bestand, jetzt=JETZT, **mehr)]


class TestRegeln:
    def test_ohne_anlass_kein_hinweis(self) -> None:
        assert _regeln(_b()) == []
        assert _regeln(_b(_a("A"), _a("B", "busy", kontext=900_000))) == []

    def test_mehrere_untaetige_sind_ein_hinweis_groesster_kontext_zuerst(self) -> None:
        h, = finde_hinweise(_b(
            _a("Klein", minuten=1500, kontext=10), _a("Gross", minuten=1500, kontext=333_000),
        ), jetzt=JETZT)
        assert h.regel == VERWAIST
        assert [a.name for a in h.agenten] == ["Gross", "Klein"]

    def test_untaetig_erst_nach_24_stunden(self) -> None:
        assert _regeln(_b(_a("A", minuten=24 * 60 - 1))) == []
        assert _regeln(_b(_a("A", minuten=24 * 60))) == [VERWAIST]

    def test_grosser_kontext_nur_im_leerlauf(self) -> None:
        assert _regeln(_b(_a("A", kontext=KONTEXT_GROSS))) == [KONTEXT]
        assert _regeln(_b(_a("A", kontext=KONTEXT_GROSS - 1))) == []
        assert _regeln(_b(_a("A", "busy", kontext=KONTEXT_GROSS))) == []

    def test_wartet_erst_nach_zehn_minuten_der_laengste_zuerst(self) -> None:
        assert _regeln(_b(_a("A", "waiting", minuten=9))) == []
        h, = finde_hinweise(
            _b(_a("Kurz", "waiting", minuten=11), _a("Lang", "waiting", minuten=50)), jetzt=JETZT)
        assert h.regel == WARTET
        assert [a.name for a in h.agenten] == ["Lang", "Kurz"]

    def test_gleicher_ordner_nur_wenn_beide_arbeiten(self) -> None:
        a, b = _a("A", "busy", cwd="C:/r/x"), _a("B", "busy", cwd="C:/r/x")
        assert _regeln(_b(a, b)) == [ORDNER]
        assert _regeln(_b(a, _a("B", cwd="C:/r/x"))) == []
        assert _regeln(_b(a, _a("B", "busy", cwd="C:/r/x", rechner="ANDERER"))) == []

    @pytest.mark.parametrize(("limits", "fenster"), [
        (Limits(fuenf_stunden=80), "5h"),
        (Limits(fuenf_stunden=79.9), ""),
        (Limits(sieben_tage=90), "7d"),
        (Limits(fuenf_stunden=81, sieben_tage=95), "7d"),
        (Limits(fuenf_stunden=99, fuenf_stunden_bis=int(JETZT.timestamp()) - 1), ""),
        (None, ""),
    ])
    def test_limit(self, limits: Limits | None, fenster: str) -> None:
        treffer = finde_hinweise(_b(limits=limits), jetzt=JETZT)
        assert "".join(h.fenster for h in treffer) == fenster

    def test_dringendes_zuerst_und_unerreichbare_zaehlen_nicht(self) -> None:
        alle = (_a("K", kontext=400_000), _a("V", minuten=3000), _a("W", "waiting", minuten=30))
        grenze = Limits(fuenf_stunden=90)
        assert _regeln(_b(*alle, limits=grenze)) == [LIMIT, WARTET, VERWAIST, KONTEXT]
        for a in alle:
            a.erreichbar = False
        assert _regeln(_b(*alle)) == []

    @pytest.mark.parametrize("zeit", ["", "kaputt"])
    def test_unlesbare_zeit_ergibt_keinen_hinweis(self, zeit: str) -> None:
        assert _regeln(_b(_a("A", letzte_zeit=zeit), _a("B", "waiting", letzte_zeit=zeit))) == []

    def test_ausgeblendet_bleibt_weg_bis_eine_neue_sitzung_dazukommt(self) -> None:
        a, b = _a("A", minuten=3000), _a("B", minuten=3000)
        verborgen = finde_hinweise(_b(a), jetzt=JETZT)[0].schluessel
        assert _regeln(_b(a), verborgen=verborgen) == []
        h, = finde_hinweise(_b(a, b), verborgen=verborgen, jetzt=JETZT)
        assert [x.name for x in h.agenten] == ["B"]

    def test_ungesicherte_notizen(self) -> None:
        a, b = Ungesichert("a", Path("a"), 5), Ungesichert("b", Path("b"), 1)
        assert _regeln(_b(), ungesichert=[a, b]) == [WISSEN]
        assert _regeln(_b(), ungesichert=[a, b], aus={WISSEN}) == []
        verborgen = finde_hinweise(_b(), ungesichert=[a], jetzt=JETZT)[0].schluessel
        assert _regeln(_b(), ungesichert=[a], verborgen=verborgen) == []
        h, = finde_hinweise(_b(), ungesichert=[a, b], verborgen=verborgen, jetzt=JETZT)
        assert h.ordner == [b]

    def test_abgeschaltete_regel(self) -> None:
        assert _regeln(_b(_a("A", minuten=3000)), aus={VERWAIST}) == []


class TestTexte:
    @pytest.mark.parametrize("sprache", ["de", "en"])
    def test_jeder_satz_nennt_name_und_zahl(self, sprache: str) -> None:
        load_locale(sprache)
        bestand = _b(
            _a("K", kontext=412_000), *(_a(f"V{i}", minuten=3000, kontext=333_000)
                                        for i in range(5)),
            _a("W", "waiting", minuten=30), _a("O1", "busy", cwd="C:\\r\\[b]x"),
            _a("O2", "busy", cwd="C:\\r\\[b]x"),
            limits=Limits(fuenf_stunden=91, fuenf_stunden_bis=int(JETZT.timestamp()) + 60))
        texte = {h.regel: hinweistext(h, lambda a: a.name)
                 for h in finde_hinweise(bestand, jetzt=JETZT)}
        assert "91" in texte[LIMIT]
        assert "K (412k)" in texte[KONTEXT]
        assert "V0 (333k)" in texte[VERWAIST]
        assert " 2 " in texte[VERWAIST], "drei Namen, der Rest als Zahl"
        assert "W (" in texte[WARTET]
        assert "[b]x" in texte[ORDNER] and "O2" in texte[ORDNER]
        assert not any("{" in text or "hint." in text for text in texte.values())


    @pytest.mark.parametrize("sprache", ["de", "en"])
    def test_ungesicherte_notizen_nennen_zahl_und_ordner(self, sprache: str) -> None:
        load_locale(sprache)
        ordner = [Ungesichert("projekt-x", Path("x"), 5), Ungesichert("y", Path("y"), 2)]
        einer, = finde_hinweise(_b(), ungesichert=ordner[:1])
        mehrere, = finde_hinweise(_b(), ungesichert=ordner)
        assert "(5)" in hinweistext(einer, str) and "projekt-x" in hinweistext(einer, str)
        assert " 7 " in hinweistext(mehrere, str) and " 2 " in hinweistext(mehrere, str)


class _Quelle(StilleQuelle):
    def __init__(self, bestand: Bestand) -> None:
        super().__init__()
        self.inhalt = bestand

    def bestand(self, *, mesh: bool = False, tokens: bool = False) -> Bestand:
        return self.inhalt


def _app() -> ChatterdomeApp:
    jetzt = datetime.now(UTC)
    app = ChatterdomeApp(quelle=_Quelle(_b(
        _a("Neu", jetzt=jetzt), _a("Alt1", minuten=3000, kontext=300, jetzt=jetzt),
        _a("Alt2", minuten=3000, kontext=200_000, jetzt=jetzt),
        _a("Voll", kontext=412_000, jetzt=jetzt))))
    app._frage_disclaimer = lambda: None  # type: ignore[method-assign]
    return app


async def _da(pilot: Any, anzahl: int) -> list[HinweisZeile]:
    for _ in range(200):
        await pilot.pause(0.02)
        zeilen = list(pilot.app.query(HinweisZeile))
        if len(zeilen) == anzahl:
            return zeilen
    raise AssertionError(f"{len(zeilen)} statt {anzahl} Hinweise")


class TestOberflaeche:
    async def test_klick_springt_der_reihe_nach(self) -> None:
        app = _app()
        async with app.run_test(size=(160, 50)) as pilot:
            zeilen = await _da(pilot, 2)
            assert zeilen[0].hinweis.regel == VERWAIST
            namen = []
            for _ in range(3):
                await pilot.click(zeilen[0])
                await pilot.pause()
                assert app._gewaehlt is not None
                namen.append(app._gewaehlt.name)
            assert namen == ["Alt2", "Alt1", "Alt2"]

    async def test_enter_springt_und_der_takt_nimmt_den_fokus_nicht(self) -> None:
        app = _app()
        async with app.run_test(size=(160, 50)) as pilot:
            zeilen = await _da(pilot, 2)
            zeilen[1].focus()
            app._bestand_uebernehmen(app._bestand)
            await pilot.pause()
            assert app.focused is zeilen[1]
            await pilot.press("enter")
            await pilot.pause()
            assert app._gewaehlt is not None and app._gewaehlt.name == "Voll"

    async def test_menue_sichert_blendet_aus_und_schaltet_ab(self) -> None:
        app = _app()
        async with app.run_test(size=(160, 50)) as pilot:
            zeilen = await _da(pilot, 2)
            await pilot.click(zeilen[0])
            await pilot.click(zeilen[0])
            await pilot.click(zeilen[0], button=3)
            await pilot.pause()
            assert len(app.screen_stack) == 2, "Rechtsklick oeffnet das Menue"
            await pilot.press("escape")
            assert app._hinweis_agent is app._gewaehlt
            app._hinweis_menue_gewaehlt("sichern")
            await pilot.pause()
            assert app._gewaehlt is not None and app._gewaehlt.name in ("Alt1", "Alt2")
            assert "Memory" in app.query_one("#eingabe", Input).value

            app._hinweis_menue_gewaehlt("ausblenden")
            rest, = await _da(pilot, 1)
            assert rest.hinweis.regel == KONTEXT
            app._hinweis_ziel = rest.hinweis
            app._hinweis_menue_gewaehlt("abschalten")
            await _da(pilot, 0)
            assert not app.query_one("#hinweise", HinweisPanel).display
            assert Einstellungen().laden()["hinweise_aus"] == [KONTEXT]

    async def test_einstellungen_schalten_wieder_ein(self) -> None:
        Einstellungen().speichern({"hinweise_aus": [KONTEXT, VERWAIST]})
        app = _app()
        async with app.run_test(size=(160, 50)) as pilot:
            await _da(pilot, 0)
            app.action_show_settings()
            for _ in range(100):
                await pilot.pause(0.02)
                if app.screen.query("#set-hinweis-kontext"):
                    break
            assert app.screen.query_one("#set-hinweis-limit", Checkbox).value
            feld = app.screen.query_one("#set-hinweis-kontext", Checkbox)
            assert not feld.value
            feld.value = True
            await pilot.press("ctrl+s")
            zeile, = await _da(pilot, 1)
            assert zeile.hinweis.regel == KONTEXT

    async def test_klick_auf_ungesicherte_notizen_zeigt_den_ordner(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ordner = tmp_path / "projekt" / "memory"
        ordner.mkdir(parents=True)
        (ordner / "MEMORY.md").write_text("- [A](a.md) - x\n", encoding="utf-8")
        (ordner / "a.md").write_text("---\nname: a\n---\nText\n", encoding="utf-8")
        monkeypatch.setattr(
            "chatterdome.tui.app.nur_lokal", lambda orte: [Ungesichert("[b]p", ordner, 1)])
        app = _app()
        async with app.run_test(size=(160, 50)) as pilot:
            zeilen = await _da(pilot, 3)
            assert zeilen[2].hinweis.regel == WISSEN
            assert "[b]p" in str(zeilen[2].tooltip)
            await pilot.click(zeilen[2])
            for _ in range(200):
                await pilot.pause(0.02)
                if app._gedaechtnis is not None:
                    break
            assert app._gedaechtnis is not None
            assert app._gedaechtnis.verzeichnis == ordner

    @pytest.mark.parametrize(("hoehe", "ansicht", "sichtbar"), [
        (50, "tabelle", True), (50, "kacheln", True),
        (34, "tabelle", True), (34, "kacheln", False), (24, "tabelle", False),
    ])
    async def test_auf_wenig_platz_gehen_die_agenten_vor(
        self, hoehe: int, ansicht: str, sichtbar: bool
    ) -> None:
        Einstellungen().speichern({"agenten_ansicht": ansicht})
        app = _app()
        async with app.run_test(size=(160, hoehe)) as pilot:
            await _da(pilot, 2)
            panel = app.query_one("#hinweise", HinweisPanel)
            assert panel.display is sichtbar
            liste = app.query_one("#agenten-kacheln" if ansicht == "kacheln" else "#agenten-daten")
            assert liste.size.height >= (11 if ansicht == "kacheln" else 4)
            if sichtbar:
                assert (panel.region.x, panel.region.right) == (
                    liste.region.x, liste.region.right), "buendig mit der Liste"
                for zeile in app.query(HinweisZeile):
                    assert panel.region.contains_region(zeile.region)

    @pytest.mark.parametrize("kaputt", ["x", None, 3, ["gibtesnicht", {}]])
    def test_kaputte_einstellung_schaltet_nichts_ab(self, kaputt: Any) -> None:
        assert ChatterdomeApp._abgeschaltete({"hinweise_aus": kaputt}) == set()
