"""Die Zentrale als Textual-Oberflaeche."""

from __future__ import annotations

import contextlib
import dataclasses
import inspect
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from textual import work
from textual.app import App, ComposeResult, ScreenStackError
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.notifications import SeverityLevel
from textual.timer import Timer
from textual.widgets import Button, Footer, Header, Input, TabbedContent, TabPane
from textual.worker import get_current_worker
from textual_themes import THEME_DISPLAY_NAMES, register_all
from textual_widgets import (
    AboutScreen,
    ClearableInput,
    ClickableLinksMixin,
    CrashGuard,
    DisclaimerScreen,
    HorizontalSplitter,
    LogPanel,
    LogRouter,
    VerticalSplitter,
)

from chatterdome import __author__, __version__, __year__, haftung
from chatterdome.i18n import current_language, t
from chatterdome.kern import absturz, eigenleben, meldung, umgebung
from chatterdome.kern.debatte import Diskussion, als_markdown, hinweis_anhaengen
from chatterdome.kern.diskussionsarchiv import Diskussionsarchiv
from chatterdome.kern.einstellungen import Einstellungen
from chatterdome.kern.gedaechtnis import (
    Gedaechtnis,
    Notiz,
    Recallbericht,
    gedaechtnis_orte,
    lade_gedaechtnis,
    uebernimm_recalls,
    zaehle_recalls,
)
from chatterdome.kern.gespraech import Abschnitt, Gespraech, Recap, recap
from chatterdome.kern.hinweise import KONTEXT, REGELN, VERWAIST, WISSEN, Hinweis, finde_hinweise
from chatterdome.kern.lokale_quelle import LokaleQuelle
from chatterdome.kern.modelle import (
    Agent,
    Auftrag,
    Bestand,
    Busbestand,
    Namenspool,
    fertig_geworden,
    kennung,
    mit_letztem_stand,
    startzeit,
)
from chatterdome.kern.protokolle import Quelle
from chatterdome.kern.sicherung import Ungesichert, nur_lokal
from chatterdome.kern.statistik import Statistik, lade_statistik
from chatterdome.kern.steuerzeichen import ohne_steuerzeichen
from chatterdome.kern.suche import Bilanz, Suchindex
from chatterdome.kern.terminals import finde
from chatterdome.kern.umgebung import rechnername
from chatterdome.tui import keymap
from chatterdome.tui.schutz import klartext, woertlich
from chatterdome.tui.starter import oeffne_ordner
from chatterdome.tui.widgets.agenten_anzeige import ROAST_FARBE, _wartetext
from chatterdome.tui.widgets.agenten_tabelle import AgentenTabelle
from chatterdome.tui.widgets.bus_detail import BusDetail
from chatterdome.tui.widgets.bus_tabelle import BusTabelle
from chatterdome.tui.widgets.diskussion_panel import (
    DiskussionsAuftrag,
    DiskussionsPanel,
    protokoll_name,
)
from chatterdome.tui.widgets.gedaechtnis_detail import GedaechtnisDetail
from chatterdome.tui.widgets.hinweis_panel import HinweisPanel, HinweisZeile
from chatterdome.tui.widgets.knopfreihe import Knopfreihe
from chatterdome.tui.widgets.kopf_panel import KopfPanel
from chatterdome.tui.widgets.notizen_tabelle import NotizenTabelle
from chatterdome.tui.widgets.recap_panel import RecapPanel
from chatterdome.tui.widgets.statistik_dashboard import StatistikDashboard
from chatterdome.tui.widgets.status_zeile import StatusZeile
from chatterdome.tui.widgets.such_panel import SuchPanel
from chatterdome.tui.widgets.verlauf_panel import Blase, VerlaufPanel

ABSENDER = "Chatterdome"
"""Absendername der Auftraege aus dieser Oberflaeche.

Sie ist keine Claude-Sitzung und hat deshalb keine Session-ID, aus der der
Bus sonst den Namen zieht. Ohne die Angabe stand in jedem Auftrag "unbekannt".
"""

MITLESEN_S = 1.5
"""So oft wird nach Neuem in der gewaehlten Sitzung gesehen."""

MITLESEN_FERN_S = 8.0

"""Ueber ssh seltener: jede Abfrage baut eine Verbindung auf."""

SICHERUNG_TAKT_S = 600.0
"""Wie oft nachgesehen wird, ob Notizen nur auf diesem Rechner liegen."""

NEUE_TAKT = 1.5
"""So oft wird nach einer eben gestarteten Sitzung gesehen."""

NEUE_FRIST = 25.0
"""Ab wann gemeldet wird, dass sie auf sich warten laesst."""

NEUE_AUFGEBEN = 600.0

NEU_DAUER = 30.0
"""So lange bleibt eine neue Sitzung hervorgehoben."""


@dataclasses.dataclass(frozen=True)
class Erwartet:
    """Eine gestartete Sitzung, die noch nicht im Bestand steht."""

    roast: bool
    seit: float
    gemeldet: bool = False


SCHNELLBEFEHLE = ("status", "pause", "done", "learn")
"""Vorformulierte Auftragstexte.

Sie fuellen NUR das Eingabefeld - abgeschickt wird weiter bewusst.

HIER STEHT NUR, WAS EIN AGENT AUCH TUN KANN. Bis zum 22.08.2026 gab es einen
Schnellbefehl "/compact", und der konnte nie funktionieren: ein Slash-Befehl
ist ein Bedienelement des Terminals, kein Werkzeug des Modells. Anthropics Doku
sagt es fuer Peer-Nachrichten ausdruecklich - "a command in the message's text,
such as /compact, arrives as plain text. Claude Code never executes it" - und
das gilt auch ueber den Inbox-Socket. Der Auftrag endete deshalb jedes Mal mit
einer Absage. Ausloesen kann /compact nur ein Mensch im Zielfenster.
"""

RESERVIERT_VORGABE = ("Operator",)
"""Gilt, bis der Namenspool gelesen ist - und weiter, wenn er nicht zu lesen war.

Mit einer leeren Liste ging ein Rundruf auch an den Operator, obwohl der Haken
dafuer aus war.
"""

STATISTIK_ALT_S = 60.0
"""Ab diesem Alter rechnet der Reiter Kennzahlen beim Oeffnen neu. Ein Durchgang
dauert Sekunden, deshalb nicht bei jedem Wechsel."""


def _schnelltext(schluessel: str) -> str:
    """Der Auftragstext zu einem Schnellbefehl.

    "Wissen sichern" nennt den Skill update-skill nur, wenn es ihn hier gibt. Er
    gehoert nicht zu Claude Code, wer ihn nicht hat, kann mit dem Namen nichts
    anfangen. Ob ihn ein anderer Rechner hat, ist von hier nicht zu sehen, deshalb
    sagt der Text, was ohne ihn zu tun ist.
    """
    skill = Path.home() / ".claude" / "skills" / "update-skill" / "SKILL.md"
    if schluessel == "learn" and skill.is_file():
        return t("quick.learn_text_skill")
    return t(f"quick.{schluessel}_text")


def _bus_datei() -> Path:
    """Pfad der Bus-Datenbank dieses Rechners."""
    rechner = rechnername().upper() or "UNBEKANNT"
    return Path.home() / ".claude" / "bus" / rechner / "bus.db"


def _nur_hier(beschriftung: str, moeglich: bool) -> str:
    """Haengt den Grund an, wenn ein Menueeintrag nur lokal geht.

    Ein ausgegrauter Eintrag ohne Begruendung ist ein Raetsel: Michael hielt
    "Agent neu starten" am 14.08.2026 fuer fehlend, weil es bei einem Agenten
    auf einem anderen Rechner grau dastand. Der Grund gehoert an die
    Beschriftung, sonst sucht man ihn im Code.
    """
    return beschriftung if moeglich else f"{beschriftung} ({t('menu.only_here')})"


class ChatterdomeApp(CrashGuard, ClickableLinksMixin, LogRouter, App[None]):
    """Beobachtet die laufenden Sitzungen und verteilt Auftraege."""

    CSS_PATH = "app.tcss"
    TITLE = "Chatterdome"
    # Textual deklariert beide als Instanzwert, ClassVar lehnt mypy deshalb ab.
    HORIZONTAL_BREAKPOINTS = [(0, "-schmal"), (130, "-breit")]  # noqa: RUF012
    VERTICAL_BREAKPOINTS = [  # noqa: RUF012
        (0, "-sehr-niedrig"), (22, "-niedrig"), (30, "-mittel"), (40, "-hoch"),
    ]

    # Keine Klassen-BINDINGS: die Belegung haengt am gewaehlten Stil, und der
    # steht erst fest, wenn die Einstellungen geladen sind. Siehe tui/keymap.py.

    def __init__(self, quelle: Quelle | None = None, fenstertitel: str = "",
                 **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._fenstertitel = fenstertitel
        """Titel des Terminal-Tabs, leer heisst: die App fasst ihn nicht an."""
        register_all(self)
        self._einstellungen = Einstellungen()
        werte = self._einstellungen.laden()
        self._keymap_vim = keymap.vim_from_settings(werte)
        self._keymap_stil = keymap.style_from_settings(werte)
        self._keymap_ergebnis = keymap.resolve(werte)
        self._tasten_binden()
        self._nur_lokal = bool(werte.get("nur_lokal", False))
        self._takt = max(2, int(werte.get("aktualisierung_sekunden", 5)))
        # Composition Root: hier wird verdrahtet. Der Parameter erlaubt es,
        # im Test eine Quelle ohne laufenden Bus einzusetzen.
        self._quelle: Quelle = quelle if quelle is not None else LokaleQuelle()
        self._bestand = Bestand(rechner="", zeit="")
        self._gewaehlt: Agent | None = None
        self._zeitgeber: list[Timer] = []
        """Die Takte, gemerkt, damit ein neues Intervall sofort gilt."""
        self._unterwegs: set[tuple[str, str]] = set()
        """(Kennung, Text) der Auftraege, deren Ergebnis noch aussteht."""
        self._wartend: set[tuple[str, str]] = set()
        """(Kennung, Sitzung) der Wartenden, die schon gemeldet sind."""
        self._beobachtet: dict[str, str] = {}
        """Kennung auf Anzeigename: wer sich melden soll, wenn er fertig ist."""
        self._beendet = False
        self._menue_ziel: Agent | None = None
        self._verlauf_blase: Blase | None = None
        self._gespraech = Gespraech()
        self._gespraech_laeuft = False
        self._gespraech_zuletzt = 0.0
        """Die Blase, auf der das Verlaufsmenue geoeffnet wurde."""

        self._letzter_speicherort = str(Path.home())
        """Startordner des Speichern-Dialogs, zieht mit dem letzten Ziel mit."""

        self._letzte_fehler: list[str] = []
        self._verbrauch: int | None = None
        """Zuletzt ermittelter Verbrauch. None, solange nie abgefragt."""

        self._bild_rechner = ""
        self._bild_pfad = ""

        self._verlauf_fehler = ""
        self._rundruf_entwurf = ""
        """Text eines Rundrufs, der niemanden erreicht hat."""
        self._reserviert: list[str] = list(RESERVIERT_VORGABE)
        """Namen aus dem Pool, die vorab vergeben sind - fuer den Rundruf."""
        self._diskussion_stopp: threading.Event | None = None
        """Gesetzt, solange eine Diskussion laeuft. Der Knopf haelt sie dann an."""
        self._archiv = Diskussionsarchiv()
        """Gespeicherte Diskussionen. Der Pfad folgt dem Einstellungsordner."""
        self._archiv_ziel = 0
        """Die Diskussion, deren Kontextmenue gerade offen ist."""
        self._laufende_diskussion: Diskussion | None = None
        """Die Diskussion, die gerade laeuft - fuer das Reinrufen."""

        self._gedaechtnis: Gedaechtnis | None = None
        """Der Notizbestand. None, solange der Tab nie geoeffnet wurde."""
        self._gedaechtnis_ort: Path | None = None
        """Der in der Auswahl gewaehlte Bestand, None fuer die Vorgabe."""

        self._notiz: Notiz | None = None

        self._busbestand: Busbestand | None = None
        """Was im Bus liegt. None, solange der Tab nie geoeffnet wurde."""

        self._auftrag: Auftrag | None = None

        self._statistik: Statistik | None = None
        self._statistik_stand = 0.0
        self._suchindex = Suchindex()
        self._index_gebaut = False
        self._index_laeuft = False
        """Die Auswertung. None, solange der Tab nie geoeffnet wurde."""

        self._vorlaeufig = False
        """Bisher ist nur der eigene Rechner da, die anderen stehen noch aus."""
        self._eigenleben = eigenleben.gemerkt(werte.get("eigenleben"))
        self._erwartet: dict[str, Erwartet] = {}
        self._neue: set[str] = set()
        """Eben gestartete Sitzungen, eine Weile hervorgehoben."""
        self._hinweise_aus = self._abgeschaltete(werte)
        self._hinweise_verborgen: set[tuple[str, str]] = set()
        """Bis zum Ende dieses Laufs ausgeblendet, siehe ``Hinweis.schluessel``."""
        self._ungesichert: list[Ungesichert] = []
        self._hinweis_ziel: Hinweis | None = None
        self._hinweis_agent: Agent | None = None
        """Wen das offene Menue beim Namen nennt."""

        self._gemeldete_systeme: dict[str, str] = {}
        self._start = time.monotonic()
        self._laeuft = False
        with contextlib.suppress(Exception):
            self.theme = str(werte.get("theme", "textual-dark"))

    # -- Aufbau ---------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        yield KopfPanel(_bus_datei(), id="kopf")
        with TabbedContent(id="bereiche"):
            with TabPane(t("tab.agents"), id="tab-agenten"), Horizontal(id="agenten-raum"):
                yield AgentenTabelle(
                    ansicht=str(self._einstellungen.laden().get("agenten_ansicht", "")),
                    id="agenten",
                )
                yield VerticalSplitter(target_id="agenten", min_size=40, id="mitte-splitter")
                with Vertical(id="verlauf-raum"):
                    yield RecapPanel(
                        offen=bool(self._einstellungen.laden().get("recap_offen", True)),
                        id="recap",
                    )
                    yield VerlaufPanel(id="verlauf")
                    yield HorizontalSplitter(target_id="verlauf", min_size=5, id="eingabe-splitter")
                    with Vertical(id="eingabe-raum"):
                        # input_id="eingabe": das innere Feld behaelt die ID,
                        # damit query_one("#eingabe", Input) ueberall gilt.
                        yield ClearableInput(
                            placeholder=t("chat.placeholder_none"),
                            tooltip=t("chat.clear"),
                            input_id="eingabe",
                            id="eingabe-zeile",
                        )
                        with Knopfreihe(id="schnellbefehle"):
                            yield Button(t("chat.send"), variant="primary", id="senden")
                            for schluessel in SCHNELLBEFEHLE:
                                yield Button(
                                    t(f"quick.{schluessel}"),
                                    variant="default",
                                    id=f"quick-{schluessel}",
                                    classes="schnell",
                                )
            with TabPane(t("tab.bus"), id="tab-bus"), Horizontal(id="bus-raum"):
                yield BusTabelle(id="bus-liste")
                yield VerticalSplitter(target_id="bus-liste", min_size=50, id="bus-splitter")
                yield BusDetail(id="bus-detail")
            with TabPane(t("tab.discussion"), id="tab-diskussion"):
                yield DiskussionsPanel(id="diskussion")
            with TabPane(t("tab.stats"), id="tab-statistik"):
                yield StatistikDashboard(id="statistik")
            with TabPane(t("tab.search"), id="tab-suche"):
                yield SuchPanel(id="suche")
            with (
                TabPane(t("tab.memory"), id="tab-gedaechtnis"),
                Horizontal(id="gedaechtnis-raum"),
            ):
                yield NotizenTabelle(id="notizen")
                yield VerticalSplitter(target_id="notizen", min_size=40, id="notizen-splitter")
                yield GedaechtnisDetail(id="gedaechtnis-detail")
        yield StatusZeile(id="status")
        yield HorizontalSplitter(target_id="bereiche", min_size=8, id="log-splitter")
        yield LogPanel(lang=current_language(), export_name="chatterdome", id="log")
        yield Footer()

    def _fenstertitel_setzen(self) -> None:
        """Setzt den Titel des Terminal-Tabs, im Takt immer wieder.

        Einmal vor dem Start genuegt nicht: der Titel stand beim Start im Tab und
        war spaeter meistens weg (Michael, 09.10.2026). Wer ihn ueberschreibt, ist
        nicht belegt - im Repo setzt ihn sonst niemand.

        Ueber den Treiber und nicht ueber ``sys.__stdout__``: waehrend die App
        laeuft, schreibt Textual aus einem eigenen Faden, und eine Sequenz daneben
        koennte mitten in einem Bild landen.
        """
        if not self._fenstertitel or self.is_headless or self.is_web:
            return
        treiber = self._driver
        if treiber is not None:
            treiber.write(f"\x1b]0;{self._fenstertitel}\x07")

    def on_mount(self) -> None:
        self._binding_texte()
        self._schreibe_log(t("log.started", version=__version__))
        if umgebung.demo():
            self._schreibe_log(t("log.demo_started"), "warning")
            self._demo_thema_vorschlagen()
        # Erst hier gemeldet: beim Binden gab es das Log noch nicht.
        for problem in self._keymap_ergebnis.problems:
            self._schreibe_log(f"[!] {problem.message}")
        self._theme_melden()
        self._takte_starten()
        self.sicherung_pruefen()
        self.set_interval(SICHERUNG_TAKT_S, self.sicherung_pruefen)
        self.set_interval(MITLESEN_S, self._gespraech_takt)
        self._fenstertitel_setzen()
        if not self._einstellungen.laden().get("log_sichtbar", True):
            self.query_one("#log", LogPanel).hide()
        # Sonst liegt der Fokus auf dem Protokoll, und die Pfeiltasten tun nichts
        # Erkennbares.
        self.query_one("#agenten", AgentenTabelle).roast_zeigen(self._eigenleben)
        self.query_one("#agenten", AgentenTabelle).fokussiere()
        self.aktualisieren()
        self.namen_laden()
        self._frage_disclaimer()

    def _merken(self, aenderungen: dict[str, Any]) -> None:
        """Speichert Einstellungen und sagt, wenn das nicht ging oder etwas ersetzt wurde.

        Jede Taste, die einen Zustand merkt, kommt hier vorbei. Eine gesperrte
        Datei darf dabei nicht die Oberflaeche beenden.
        """
        try:
            sicherung = self._einstellungen.speichern(aenderungen)
        except OSError as fehler:
            text = t("log.settings_failed", fehler=fehler)
            self._schreibe_log(text, "error")
            self.notify(text, severity="error")
            return
        if sicherung is not None:
            text = t("log.settings_backup", pfad=sicherung)
            self._schreibe_log(text, "warning")
            self.notify(text, severity="warning", timeout=15)

    def _takte_starten(self) -> None:
        """Startet die Takte, beim Aendern des Intervalls von vorn."""
        for zeitgeber in self._zeitgeber:
            zeitgeber.stop()
        self._zeitgeber = [
            self.set_interval(self._takt, self._takt_abfrage),
            self.set_interval(self._takt, self._fenstertitel_setzen),
        ]

    def on_unmount(self) -> None:
        self._diskussion_abbrechen()

    def call_from_thread(
        self, callback: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Any:
        """Wie in Textual, nur ohne Fehler, wenn die Oberflaeche schon abgebaut ist.

        Beim Beenden ist fast immer eine Abfrage unterwegs. Ihr Ergebnis suchte
        dann Widgets, die es nicht mehr gibt, und die App endete mit einem Traceback.
        """
        async def ausfuehren() -> Any:
            try:
                ergebnis = callback(*args, **kwargs)
                return await ergebnis if inspect.isawaitable(ergebnis) else ergebnis
            except (NoMatches, ScreenStackError):
                # Textual setzt das zurueck, bevor das erste Widget verschwindet. Ein
                # bestimmtes Widget taugt nicht als Zeichen, sie gehen nacheinander.
                if self.is_running:
                    raise
                return None

        return super().call_from_thread(ausfuehren)

    def notify(
        self,
        message: str,
        *,
        title: str = "",
        severity: SeverityLevel = "information",
        timeout: float | None = None,
        markup: bool = False,
    ) -> None:
        """Wie in Textual, nur ohne Auszeichnungen.

        Fast jede Meldung traegt einen Namen, einen Pfad oder eine Fehlerausgabe.
        Textual liest sie sonst als Markup, und ``[/x]`` darin beendet die App.
        """
        super().notify(ohne_steuerzeichen(message), title=title, severity=severity,
                       timeout=timeout, markup=markup)

    # -- Verweise -------------------------------------------------------

    def _verweis_nummer(self, ziel: str) -> int:
        """Die Nummer eines Klick-Ziels, fuer dasselbe Ziel immer dieselbe.

        Die Statuszeile und das Gedaechtnis zeichnen dauernd neu. Vorher bekam
        jeder Durchgang eine neue Nummer, und das Verzeichnis wuchs ohne Ende.
        """
        verzeichnis: dict[int, str] = self._link_registry
        for nummer, bekannt in verzeichnis.items():
            if bekannt == ziel:
                return nummer
        self._link_counter += 1
        neu: int = self._link_counter
        self._link_registry[neu] = ziel
        return neu

    def link_markup(self, text: str, target: str) -> str:
        """Wie im Mixin, aber ohne fuer dasselbe Ziel eine neue Nummer anzulegen."""
        if not target:
            return text
        return f"[@click=app.open_link({self._verweis_nummer(target)})]{text}[/]"

    def _oeffne_ziel(self, ziel: str) -> None:
        self.action_open_link(str(self._verweis_nummer(ziel)))

    def _binding_texte(self) -> None:
        """Setzt Beschriftung und Tooltip der Bindings zur Laufzeit.

        ``BindingsMap.bind()`` nimmt kein Tooltip-Argument, deshalb hier per
        ``dataclasses.replace``. Die Beschriftung wird mit gesetzt, damit ein
        spaeter geladenes Sprachpaket auch den Footer erreicht.
        """
        for taste, liste in self._bindings.key_to_bindings.items():
            for i, binding in enumerate(liste):
                beschriftung = keymap.LABEL_KEYS.get(binding.action)
                if beschriftung is None:
                    continue
                tooltip = keymap.TOOLTIP_KEYS.get(binding.action)
                self._bindings.key_to_bindings[taste][i] = dataclasses.replace(
                    binding,
                    description=t(beschriftung),
                    tooltip=t(tooltip) if tooltip else binding.tooltip,
                )

    def _tasten_binden(self) -> None:
        """Bindet die Tasten der aktiven Belegung, siehe ``tui/keymap.py``."""
        for action, binding in self._keymap_ergebnis.bindings.items():
            self._bindings.bind(
                ",".join(binding.keys),
                action,
                t(keymap.LABEL_KEYS.get(action, action)),
                key_display=keymap.key_display(binding.keys[0]),
                show=binding.show,
                priority=binding.priority,
            )

    @property
    def vim_navigation(self) -> bool:
        """Ob die Tabellen die Vim-Ebene bekommen. Sie fragen das beim Einhaengen ab."""
        return self._keymap_vim

    def tastenhinweis(self, action: str) -> str:
        """Die Taste einer Aktion, so wie sie in einer Meldung stehen soll."""
        return keymap.key_hint(self._keymap_ergebnis.bindings, action)

    def _frage_disclaimer(self) -> None:
        if haftung.zugestimmt():
            return
        self.push_screen(
            DisclaimerScreen(
                app_name=f"chatterdome {__version__}",
                lang=current_language(),
                author=__author__,
                title=haftung.titel(),
                intro=haftung.einleitung(),
                duties=haftung.zusicherungen(),
                footer=f"© {__year__} {__author__} · github.com/michaelblaess/chatterdome",
            ),
            callback=self._disclaimer_beantwortet,
        )

    def _disclaimer_beantwortet(self, angenommen: bool | None) -> None:
        if not angenommen:
            self.exit()
            return
        haftung.festhalten()

    # -- Abfrage --------------------------------------------------------

    def _takt_abfrage(self) -> None:
        if not self._laeuft:
            self.aktualisieren()

    @work(thread=True, exclusive=True, group="abfrage")
    def aktualisieren(self, tokens: bool = False) -> None:
        """Holt den Bestand. Laeuft im Thread, weil der Unterprozess blockiert.

        Beim ersten Mal erst nur den eigenen Rechner: ein anderer, der nicht
        antwortet, soll die eigenen Agenten nicht aufhalten.
        """
        self._laeuft = True
        mesh = not self._nur_lokal
        try:
            if mesh and not self._bestand.zeit:
                eigene = self._quelle.bestand()
                if eigene.zeit:
                    self.call_from_thread(self._bestand_uebernehmen, eigene, vorlaeufig=True)
            bestand = self._quelle.bestand(mesh=mesh, tokens=tokens)
        finally:
            self._laeuft = False
        self.call_from_thread(self._bestand_uebernehmen, bestand, tokens)

    def _bestand_uebernehmen(
        self, bestand: Bestand, verbrauch: bool = False, *, vorlaeufig: bool = False
    ) -> None:
        # Vor der ersten Abfrage gibt es keinen Stand, mit dem sich vergleichen laesst.
        alt = self._bestand if self._bestand.zeit else None
        # Eine gescheiterte Abfrage beweist nicht, dass jemand weg ist.
        bestand = mit_letztem_stand(bestand, alt)
        self._bestand = bestand
        with contextlib.suppress(NoMatches):
            self.query_one("#diskussion", DiskussionsPanel).agenten_setzen(
                bestand.agenten, bestand.rechner)
        # Den Wert MERKEN, nicht nur ein Sichtbar-Flag setzen: die naechste
        # Taktabfrage laeuft ohne --tokens und liefert wieder 0. Wer nur ein
        # Flag setzt, zeigt ab dann eine Null als waere sie gemessen.
        if verbrauch and bestand.vollstaendig:
            self._verbrauch = bestand.tokens
        laufzeit = int((time.monotonic() - self._start) * 1000)
        self.query_one("#kopf", KopfPanel).uebernehmen(
            bestand, nur_lokal=self._nur_lokal, laufzeit_ms=laufzeit
        )
        self.query_one("#agenten", AgentenTabelle).uebernehmen(bestand.agenten)
        self.query_one("#status", StatusZeile).uebernehmen(bestand, verbrauch=self._verbrauch)
        self._hinweise_zeigen()
        # Wer auf einem anderen Rechner schon beim Start wartete, ist nicht neu.
        self._wartende_melden(None if self._vorlaeufig else alt, bestand)
        self._vorlaeufig = vorlaeufig or (self._vorlaeufig and not bestand.vollstaendig)
        self._beobachtete_melden(alt, bestand)
        self._neue_begruessen(bestand)

        # Betriebssystem je Rechner einmalig ins Protokoll - dauerhaft in
        # der Tabelle waere es eine Spalte, die in jeder Zeile dasselbe sagt.
        neu = {r: s for r, s in bestand.systeme.items() if self._gemeldete_systeme.get(r) != s}
        for rechner, system in neu.items():
            self._schreibe_log(t("log.systems", rechner=rechner, system=system))
        self._gemeldete_systeme.update(neu)

        # Nur bei Aenderung melden. Ein dauerhaft offline stehender Rechner
        # wuerde sonst im Sekundentakt dieselbe Zeile schreiben und das
        # Protokoll unbrauchbar machen.
        if bestand.fehler != self._letzte_fehler:
            for grund in bestand.fehler:
                self._schreibe_log(t("log.refresh_failed", fehler=grund), "warning")
            self._letzte_fehler = list(bestand.fehler)

    # -- Hinweise -------------------------------------------------------

    @staticmethod
    def _abgeschaltete(werte: dict[str, Any]) -> set[str]:
        roh = werte.get("hinweise_aus")
        return {r for r in roh if r in REGELN} if isinstance(roh, list) else set()

    def _hinweise_zeigen(self) -> None:
        tabelle = self.query_one("#agenten", AgentenTabelle)
        self.query_one("#hinweise", HinweisPanel).zeigen(
            finde_hinweise(
                self._bestand, ungesichert=self._ungesichert,
                aus=self._hinweise_aus, verborgen=self._hinweise_verborgen),
            tabelle.beschriftung,
        )

    @work(thread=True, exclusive=True, group="sicherung")
    def sicherung_pruefen(self) -> None:
        """Sieht nach, welche Notizen es nur auf diesem Rechner gibt.

        Im Thread, weil je Ordner in einem Repo ein git startet. Selten, weil sich
        daran kaum etwas aendert.
        """
        if umgebung.demo() or WISSEN in self._hinweise_aus:
            return
        orte = [(o.name, o.pfad) for o in gedaechtnis_orte()]
        eigen = self._gedaechtnis_eigen()
        if eigen and Path(eigen) not in [pfad for _, pfad in orte]:
            orte.insert(0, (Path(eigen).name, Path(eigen)))
        self.call_from_thread(self._sicherung_uebernehmen, nur_lokal(orte))

    def _sicherung_uebernehmen(self, ungesichert: list[Ungesichert]) -> None:
        self._ungesichert = ungesichert
        self._hinweise_zeigen()

    def on_hinweis_zeile_angeklickt(self, ereignis: HinweisZeile.Angeklickt) -> None:
        """Zur Sitzung springen, bei jedem weiteren Klick zur naechsten."""
        if ereignis.hinweis.ordner:
            # Der Reiter zeigt den groessten betroffenen Ordner.
            self._gedaechtnis_ort = ereignis.hinweis.ordner[0].pfad
            self._notiz = None
            self.action_show_memory()
            return
        agenten = ereignis.hinweis.agenten
        if not agenten:
            return
        jetzt = kennung(self._gewaehlt) if self._gewaehlt is not None else ""
        kennungen = [kennung(a) for a in agenten]
        stelle = kennungen.index(jetzt) + 1 if jetzt in kennungen else 0
        self._waehle(agenten[stelle % len(agenten)])

    def on_hinweis_zeile_menue_gewuenscht(self, ereignis: HinweisZeile.MenueGewuenscht) -> None:
        from textual_widgets import ContextMenuItem, ContextMenuScreen

        self._hinweis_ziel = ereignis.hinweis
        self._hinweis_agent = None
        if ereignis.hinweis.regel in (VERWAIST, KONTEXT):
            # Wer aus der Reihe schon gewaehlt ist, bleibt es.
            jetzt = kennung(self._gewaehlt) if self._gewaehlt is not None else ""
            agenten = ereignis.hinweis.agenten
            self._hinweis_agent = next((a for a in agenten if kennung(a) == jetzt), agenten[0])
        agent = self._hinweis_agent
        name = self.query_one("#agenten", AgentenTabelle).beschriftung(agent) if agent else ""
        self.push_screen(
            ContextMenuScreen([
                *([ContextMenuItem("sichern", t("hint.menu_learn", name=name)),
                   ContextMenuItem.separator()] if agent else []),
                ContextMenuItem("ausblenden", t("hint.menu_hide")),
                ContextMenuItem("abschalten", t("hint.menu_off")),
                ContextMenuItem.separator(),
                ContextMenuItem("einstellungen", t("hint.menu_settings")),
            ], at=ereignis.bei),
            callback=self._hinweis_menue_gewaehlt,
        )

    def _hinweis_menue_gewaehlt(self, auswahl: str | None) -> None:
        hinweis = self._hinweis_ziel
        if auswahl is None or hinweis is None:
            return
        if auswahl == "sichern":
            if self._hinweis_agent is not None and self._waehle(self._hinweis_agent):
                self._schnellbefehl("learn")
            return
        if auswahl == "einstellungen":
            self._einstellungen_oeffnen("tab-hinweise")
            return
        if auswahl == "ausblenden":
            self._hinweise_verborgen |= hinweis.schluessel
        elif auswahl == "abschalten":
            self._hinweise_aus.add(hinweis.regel)
            self._merken({"hinweise_aus": sorted(self._hinweise_aus)})
            self.notify(t("hint.off", regel=t(f"hint.rule_{hinweis.regel}")))
        self._hinweise_zeigen()

    # -- Wartende und Beobachtete ---------------------------------------

    def _wartende_melden(self, alt: Bestand | None, neu: Bestand) -> None:
        """Sagt einmal Bescheid, wenn eine Sitzung in den Wartezustand kommt."""
        jetzt = {(kennung(a), a.session_id): a for a in neu.wartende}
        if alt is not None:
            tabelle = self.query_one("#agenten", AgentenTabelle)
            for schluessel, agent in jetzt.items():
                if schluessel in self._wartend:
                    continue
                text = f"{tabelle.beschriftung(agent)} {_wartetext(agent)}"
                self.notify(text, severity="warning")
                self._schreibe_log(text, "warning")
        # Wer gerade nicht erreichbar ist, wartet vermutlich noch. Ohne das kaeme
        # die Meldung nach jedem Aussetzer des Rechners noch einmal.
        unbekannt = {(kennung(a), a.session_id) for a in neu.agenten if not a.erreichbar}
        self._wartend = set(jetzt) | (self._wartend & unbekannt)

    def _beobachtete_melden(self, alt: Bestand | None, neu: Bestand) -> None:
        """Bescheid, wenn fertig - einmalig, danach ist die Beobachtung aus."""
        if not self._beobachtet:
            return
        for agent in fertig_geworden(alt, neu, set(self._beobachtet)):
            name = self._beobachtet.pop(kennung(agent))
            text = t("watch.done", name=name)
            self.notify(text)
            self._schreibe_log(text, "success")
            if not umgebung.demo():
                self._aufs_handy(t("watch.title"), f"{agent.name}@{agent.rechner.upper()}")
        if neu.vollstaendig:
            da = {kennung(a) for a in neu.agenten}
            eigener = f"{neu.rechner.upper()}/"
            for weg in set(self._beobachtet) - da:
                if self._nur_lokal and not weg.startswith(eigener):
                    continue  # Ausgeblendet, nicht verschwunden.
                self.notify(t("watch.gone", name=self._beobachtet.pop(weg)), severity="warning")
        self.query_one("#agenten", AgentenTabelle).beobachten(self._beobachtet)

    def _beobachten_umschalten(self, agent: Agent) -> None:
        tabelle = self.query_one("#agenten", AgentenTabelle)
        name = tabelle.beschriftung(agent)
        if self._beobachtet.pop(kennung(agent), None) is None:
            self._beobachtet[kennung(agent)] = name
            self.notify(t("watch.on", name=name))
        else:
            self.notify(t("watch.off", name=name))
        tabelle.beobachten(self._beobachtet)

    def _eigener_ton(self) -> str:
        return str(self._einstellungen.laden().get("roast_text") or "")

    def _roast_merken(self, sitzung: str, an: bool) -> None:
        self._eigenleben = eigenleben.umgeschaltet(self._eigenleben, sitzung, an)
        self._merken({"eigenleben": self._eigenleben})
        self.query_one("#agenten", AgentenTabelle).roast_zeigen(self._eigenleben)

    def _eigenleben_umschalten(self, agent: Agent) -> None:
        """Schickt der Sitzung die Regeln. Gemerkt wird erst, was angekommen ist."""
        if self._demo_gesperrt():
            return
        self._roast_schicken(agent, agent.session_id not in self._eigenleben)

    def _roast_schicken(self, agent: Agent, an: bool) -> None:
        text = eigenleben.auftrag(an, current_language(), self._eigener_ton())
        if (kennung(agent), text) in self._unterwegs:
            return
        self._unterwegs.add((kennung(agent), text))
        self._eigenleben_schicken(agent, text, an)

    @work(thread=True, group="senden")
    def _eigenleben_schicken(self, agent: Agent, text: str, an: bool) -> None:
        fehler = self._quelle.senden(
            agent.name, text, quittung=True, host=agent.rechner, von=ABSENDER)
        self.call_from_thread(self._eigenleben_fertig, agent, text, an, fehler)

    def _eigenleben_fertig(self, agent: Agent, text: str, an: bool, fehler: str) -> None:
        self._unterwegs.discard((kennung(agent), text))
        name = self.query_one("#agenten", AgentenTabelle).beschriftung(agent)
        if fehler:
            self._schreibe_log(t("log.send_failed", name=name, fehler=fehler), "error")
            self.notify(fehler, severity="error")
            return
        self._roast_merken(agent.session_id, an)
        self.notify(t("wit.on" if an else "wit.off", name=name))

    @work(thread=True, group="meldung")
    def _aufs_handy(self, titel: str, text: str) -> None:
        fehler = meldung.melde(titel, text)
        if fehler:
            self.call_from_thread(
                self._schreibe_log, t("log.push_failed", fehler=fehler), "warning")

    def action_next_waiting(self) -> None:
        """Springt zur naechsten Sitzung, die auf eine Entscheidung wartet."""
        self._wechsle_reiter("tab-agenten")
        tabelle = self.query_one("#agenten", AgentenTabelle)
        ziel = tabelle.naechster_wartender()
        if ziel is None and self._bestand.wartende:
            # Der Filter verbirgt sie. Dann ist der Filter im Weg, nicht die Taste.
            self.query_one("#agenten-filter", Input).value = ""
            tabelle.setze_filter("")
            ziel = tabelle.naechster_wartender()
        if ziel is None:
            self.notify(t("notify.none_waiting"))
            return
        self._waehle(ziel)
        tabelle.fokussiere()

    def _waehle(self, agent: Agent) -> bool:
        """Macht genau diesen Agenten zum Empfaenger, sofort und nicht erst per Nachricht."""
        if not self.query_one("#agenten", AgentenTabelle).waehle(agent):
            self.notify(t("notify.agent_gone", name=agent.name), severity="warning")
            return False
        self._auswahl_uebernehmen(agent)
        return True

    def _wechsle_reiter(self, reiter: str) -> bool:
        """:returns: Ob gewechselt wurde. Dann laedt ``TabActivated`` den Inhalt."""
        bereiche = self.query_one("#bereiche", TabbedContent)
        if bereiche.active == reiter:
            return False
        bereiche.active = reiter
        return True

    # -- Gedaechtnis ----------------------------------------------------

    @work(thread=True, exclusive=True, group="gedaechtnis")
    def gedaechtnis_laden(self, mit_abrufen: bool = True) -> None:
        """Liest die Notizen und danach die Abrufe aus den Transkripten.

        Beides im Thread: das Lesen der Notizen dauert bei kaltem
        Zwischenspeicher rund zwei Sekunden, der Durchgang durch die
        Transkripte je nach Bestand deutlich laenger. Die Tabelle steht
        deshalb schon, bevor die Abrufe gezaehlt sind.
        """
        lauf = get_current_worker()
        pfad = self._gedaechtnis_pfad()
        orte = [(ort.name, str(ort.pfad)) for ort in gedaechtnis_orte()]
        eigen = self._gedaechtnis_eigen()
        if eigen:
            orte = [(t("mem.place_setting", name=Path(eigen).name), eigen),
                    *((name, ort) for name, ort in orte if Path(ort) != Path(eigen))]
        bestand = lade_gedaechtnis(pfad)
        # Ein Thread laesst sich nicht abbrechen: ist inzwischen ein anderer Bestand
        # gewaehlt, darf dieser hier nicht mehr ankommen.
        if lauf.is_cancelled:
            return
        self.call_from_thread(self._gedaechtnis_uebernehmen, bestand, orte)
        if not mit_abrufen or not bestand.notizen:
            return
        bericht = zaehle_recalls(Path.home() / ".claude" / "projects", bestand.alle_namen())
        if not lauf.is_cancelled:
            self.call_from_thread(self._abrufe_uebernehmen, bericht)

    def _gedaechtnis_eigen(self) -> str:
        """Der Ordner aus den Einstellungen, leer ohne Angabe."""
        return str(self._einstellungen.laden().get("gedaechtnis_pfad", "")).strip()

    def _gedaechtnis_pfad(self) -> Path:
        """Der angezeigte Bestand: Auswahl, dann Einstellung, dann was Claude Code benutzt."""
        if self._gedaechtnis_ort is not None:
            return self._gedaechtnis_ort
        eigen = self._gedaechtnis_eigen()
        return Path(eigen) if eigen else gedaechtnis_orte()[0].pfad

    def on_notizen_tabelle_ort_gewaehlt(self, ereignis: NotizenTabelle.OrtGewaehlt) -> None:
        self._gedaechtnis_ort = Path(ereignis.pfad)
        self._notiz = None
        self.gedaechtnis_laden()

    def _gedaechtnis_uebernehmen(
        self, bestand: Gedaechtnis, orte: list[tuple[str, str]] | None = None
    ) -> None:
        self._gedaechtnis = bestand
        tabelle = self.query_one("#notizen", NotizenTabelle)
        if orte is not None:
            tabelle.orte_setzen(orte, str(bestand.verzeichnis))
        tabelle.uebernehmen(bestand.notizen)
        detail = self.query_one("#gedaechtnis-detail", GedaechtnisDetail)
        detail.setze_bestand(bestand)
        detail.setze_laeuft(bool(bestand.notizen))
        if not bestand.notizen:
            self._schreibe_log(
                t("log.memory_missing", pfad=str(self._gedaechtnis_pfad())), "warning"
            )
            return
        self._schreibe_log(
            t("log.memory_loaded", anzahl=bestand.anzahl, zeilen=bestand.index_zeilen)
        )

    def _abrufe_uebernehmen(self, bericht: Recallbericht) -> None:
        if self._gedaechtnis is None:
            return
        uebernimm_recalls(self._gedaechtnis, bericht)
        detail = self.query_one("#gedaechtnis-detail", GedaechtnisDetail)
        detail.setze_laeuft(False)
        # Die Tabelle traegt die Abrufe in einer eigenen Spalte, sie muss also
        # neu gebaut werden - die Auswahl bleibt dabei stehen.
        self.query_one("#notizen", NotizenTabelle).uebernehmen(self._gedaechtnis.notizen)
        detail.setze_bestand(self._gedaechtnis)
        self._schreibe_log(
            t("log.memory_recalls", zugeordnet=bericht.zugeordnet, dateien=bericht.dateien)
        )

    def on_notizen_tabelle_ausgewaehlt(self, ereignis: NotizenTabelle.Ausgewaehlt) -> None:
        self._notiz = ereignis.notiz
        self.query_one("#gedaechtnis-detail", GedaechtnisDetail).setze_notiz(ereignis.notiz)

    def on_tabbed_content_tab_activated(self, ereignis: TabbedContent.TabActivated) -> None:
        """Laedt den Inhalt eines Reiters beim Oeffnen.

        Wer den Tab nie oeffnet, zahlt den Durchgang durch die Transkripte
        auch nicht. Bus und Suchindex sind in Millisekunden aufgefrischt und
        kommen deshalb jedes Mal neu, die Kennzahlen erst nach einer Weile.
        """
        if ereignis.pane.id == "tab-gedaechtnis" and self._gedaechtnis is None:
            self.gedaechtnis_laden()
        elif ereignis.pane.id == "tab-bus":
            self.bus_laden()
        elif ereignis.pane.id == "tab-suche":
            self.index_vorbereiten()
        elif ereignis.pane.id == "tab-statistik" and (
            self._statistik is None or time.monotonic() - self._statistik_stand > STATISTIK_ALT_S
        ):
            self._statistik_neu()
        if ereignis.pane.id == "tab-diskussion":
            self._diskussionsarchiv_zeigen()
        self._statuszeile_fuer_reiter()

    def action_show_memory(self) -> None:
        """Zeigt den Gedaechtnis-Tab und liest den Bestand neu ein."""
        # Beim ersten Oeffnen laedt schon der Wechsel.
        if not self._wechsle_reiter("tab-gedaechtnis") or self._gedaechtnis is not None:
            self.gedaechtnis_laden()

    # -- Volltextsuche --------------------------------------------------

    def action_show_search(self) -> None:
        """Zeigt den Suchreiter und setzt den Cursor gleich ins Eingabefeld."""
        if not self._wechsle_reiter("tab-suche"):
            self.index_vorbereiten()
        self.query_one("#suche", SuchPanel).fokussiere()

    def index_vorbereiten(self) -> None:
        """Bringt den Index bei jedem Oeffnen des Reiters auf Stand.

        Bis zum 30.12.2026 lief das einmal je Programmlauf, und was danach
        geschrieben wurde, fand niemand. Ein Lauf ohne Aenderung dauert unter
        einer Hundertstelsekunde.

        Der Merker verhindert zwei Laeufe gleichzeitig. Er faellt in jedem
        Ausgang wieder, auch nach einem Fehler.
        """
        if self._index_laeuft:
            return
        self._index_laeuft = True
        self.index_bauen()

    @work(thread=True, exclusive=True, group="suchindex")
    def index_bauen(self) -> None:
        """Bringt den Suchindex auf Stand.

        Im Thread, weil der erste Lauf ueber den ganzen Bestand geht - gemessen
        1,8 s fuer 98 Transkripte. Jeder weitere Lauf fasst nur an, was sich
        geaendert hat, und ist damit unter einer Hundertstelsekunde durch.
        """
        panel = self.query_one("#suche", SuchPanel)

        def melde(erledigt: int, gesamt: int) -> None:
            self.call_from_thread(panel.zeige_aufbau, erledigt, gesamt)

        try:
            bilanz = self._suchindex.aktualisiere(melde=melde)
            dateien, stuecke = self._suchindex.bestand()
        except Exception:
            # Ohne das bliebe der Merker stehen und der Reiter dauerhaft leer.
            self.call_from_thread(self._index_gescheitert)
            raise
        self.call_from_thread(self._index_fertig, bilanz, dateien, stuecke)

    def _index_gescheitert(self) -> None:
        self._index_laeuft = False

    def _index_fertig(self, bilanz: Bilanz, dateien: int, stuecke: int) -> None:
        erstmals = not self._index_gebaut
        self._index_gebaut = True
        self._index_laeuft = False
        panel = self.query_one("#suche", SuchPanel)
        neues = bool(bilanz.neu or bilanz.aktualisiert or bilanz.entfernt)
        frage = panel.frage
        if not frage.strip():
            panel.zeige_bestand(bilanz, dateien, stuecke)
        elif erstmals or neues:
            # Waehrend des Aufbaus getippt oder schon gesucht: noch einmal fragen,
            # sonst bleibt ein "0 Treffer" stehen, das nicht mehr stimmt.
            panel.zeige(self._suchindex.suche(frage), frage)
        # Nur melden, wenn wirklich etwas passiert ist - ein Lauf ohne Aenderung
        # ist der Regelfall und gehoert nicht ins Protokoll.
        if neues:
            self._schreibe_log(
                t(
                    "log.index_done",
                    dateien=dateien,
                    neu=bilanz.neu,
                    aktualisiert=bilanz.aktualisiert,
                    entfernt=bilanz.entfernt,
                    s=f"{bilanz.dauer_s:.1f}",
                )
            )

    def on_such_panel_suche_geaendert(self, ereignis: SuchPanel.SucheGeaendert) -> None:
        """Beantwortet eine Eingabe. Laeuft im Ereignisstrang - 1 bis 2 ms."""
        panel = self.query_one("#suche", SuchPanel)
        panel.zeige(self._suchindex.suche(ereignis.text), ereignis.text)

    def on_such_panel_treffer_gewaehlt(self, ereignis: SuchPanel.TrefferGewaehlt) -> None:
        """Oeffnet das Transkript hinter einem Treffer im zustaendigen Programm.

        Ein eigener Transkriptleser waere der naechste Schritt - bis dahin ist
        die Datei selbst der ehrlichste Weg: sie ist da, sie ist lesbar, und
        niemand muss einen Pfad abtippen. Geoeffnet wird ueber die Mechanik des
        ClickableLinksMixin, damit es nur EINE plattformabhaengige Stelle gibt.
        """
        self._oeffne_ziel(str(ereignis.treffer.pfad))

    # -- Message-Bus ----------------------------------------------------

    @work(thread=True, exclusive=True, group="busbestand")
    def bus_laden(self) -> None:
        """Liest den gesamten Busbestand.

        Im Thread, weil dahinter ein Prozessstart steckt - unter Windows
        allein dafuer 70 bis 105 ms, dazu das Lesen der Datenbank.
        """
        bestand = self._quelle.bestandsverlauf()
        self.call_from_thread(self._bus_uebernehmen, bestand)

    def _bus_uebernehmen(self, bestand: Busbestand) -> None:
        self._busbestand = bestand
        detail = self.query_one("#bus-detail", BusDetail)
        detail.setze_laeuft(False)
        detail.setze_bestand(bestand)
        # Nach dem Detail: die Tabelle meldet ihren gefilterten Ausschnitt
        # zurueck, und der soll den soeben gesetzten Gesamtbestand ueberschreiben.
        self.query_one("#bus-liste", BusTabelle).uebernehmen(bestand.auftraege)
        if bestand.fehler:
            self._schreibe_log(t("log.bus_failed", fehler=bestand.fehler), "error")
            return
        self._schreibe_log(t("log.bus_loaded", anzahl=len(bestand.auftraege)))

    def on_bus_tabelle_ausgewaehlt(self, ereignis: BusTabelle.Ausgewaehlt) -> None:
        self._auftrag = ereignis.auftrag
        self.query_one("#bus-detail", BusDetail).setze_auftrag(ereignis.auftrag)

    def on_bus_tabelle_filter_geaendert(self, ereignis: BusTabelle.FilterGeaendert) -> None:
        # Die Kennzahlen rechts zeigen den SICHTBAREN Ausschnitt. Wer filtert,
        # will wissen, was in diesem Ausschnitt offen ist - nicht im Ganzen.
        self.query_one("#bus-detail", BusDetail).setze_sichtbar(ereignis.sichtbar)

    def action_show_bus(self) -> None:
        """Zeigt den Bus-Tab und liest den Bestand neu ein."""
        if not self._wechsle_reiter("tab-bus"):
            self.bus_laden()

    # -- Statistik ------------------------------------------------------

    @work(thread=True, exclusive=True, group="statistik")
    def statistik_laden(self) -> None:
        """Wertet Transkripte und Bus aus.

        Im Thread, weil der Durchgang durch die Transkripte gemessen 2,3 s
        dauert (369 MB). Der Busbestand kommt aus derselben Quelle wie im
        Bus-Tab - er wird hier eigens geholt, damit der Statistik-Tab auch
        ohne vorher geoeffneten Bus-Tab vollstaendig ist.
        """
        bus = self._quelle.bestandsverlauf()
        # Die laufenden Sitzungen kommen aus dem zuletzt geholten Bestand statt
        # aus einer eigenen Abfrage: die kostet eine Sekunde und die Zahl aendert
        # sich in dieser Zeitspanne nicht.
        laufend = {a.session_id for a in self._bestand.agenten if a.session_id}
        ergebnis = lade_statistik(
            Path.home() / ".claude" / "projects",
            bus.auftraege,
            laufende=laufend,
        )
        self.call_from_thread(self._statistik_uebernehmen, ergebnis)

    def _statistik_uebernehmen(self, ergebnis: Statistik) -> None:
        self._statistik = ergebnis
        self._statistik_stand = time.monotonic()
        self.query_one("#statistik", StatistikDashboard).setze_statistik(ergebnis)
        self._schreibe_log(
            t(
                "log.stats_loaded",
                anfragen=ergebnis.anfragen_gesamt,
                sekunden=f"{ergebnis.dauer_s:.1f}",
            )
        )

    def action_show_stats(self) -> None:
        """Zeigt den Statistik-Tab und rechnet neu."""
        if not self._wechsle_reiter("tab-statistik") or self._statistik is not None:
            self._statistik_neu()

    def _statistik_neu(self) -> None:
        # Sofort als frisch vormerken, sonst rechnet der Reiterwechsel, der auf
        # die Taste folgt, ein zweites Mal.
        self._statistik_stand = time.monotonic()
        self.query_one("#statistik", StatistikDashboard).setze_laeuft(True)
        self.statistik_laden()

    @work(thread=True, group="namen")
    def namen_laden(self) -> None:
        """Holt den Namenspool.

        Bewusst NICHT im Sekundentakt: der Pool aendert sich nur, wenn ein
        Agent startet oder endet - ein Unterprozess je Aktualisierung waere
        reine Verschwendung.
        """
        pool = self._quelle.namen()
        self.call_from_thread(self._namen_uebernehmen, pool)

    def _namen_uebernehmen(self, pool: Namenspool) -> None:
        if pool.fehler:
            # Der letzte Stand bleibt. Null freie Namen waere eine falsche Zahl.
            self._schreibe_log(t("log.names_failed", fehler=pool.fehler), "warning")
            return
        self._reserviert = list(pool.reserviert)
        self.query_one("#kopf", KopfPanel).namen_setzen(pool.motiv, len(pool.frei))

    @work(thread=True, exclusive=True, group="verlauf")
    def verlauf_laden(self, agent: Agent) -> None:
        # Der Verlauf haengt an der SITZUNG, nicht am Namen. Bis zum 15.09.2026
        # ging hier nur der Name hinaus, und unter "Charlene" standen Auftraege
        # vom 31.07. an eine Sitzung, die es seit Wochen nicht mehr gab.
        seit = startzeit(self._bestand.zeit, agent.laufzeit_ms)
        auftraege, fehler = self._quelle.verlauf_mit_fehler(
            agent.name, session_id=agent.session_id, seit=seit)
        self.call_from_thread(self._verlauf_zeigen, agent, auftraege, fehler)

    def _verlauf_zeigen(self, agent: Agent, auftraege: list[Any], fehler: str = "") -> None:
        # Die Sperre prueft Name, Rechner UND Sitzung. Bis zum 09.08.2026 hiess
        # es hier nur "!= name", und beim Sprung von Petra@SENZA auf
        # Petra@RAINBOW blieb der Verlauf des einen neben der Zeile des anderen
        # stehen. Seit der Verlauf an der Sitzung haengt, gehoert sie dazu.
        gewaehlt = self._gewaehlt
        if (
            gewaehlt is None
            or gewaehlt.name != agent.name
            or gewaehlt.rechner != agent.rechner
            or gewaehlt.session_id != agent.session_id
        ):
            return  # Auswahl hat sich waehrenddessen geaendert
        titel = self.query_one("#agenten", AgentenTabelle).beschriftung(gewaehlt)
        self.query_one("#verlauf", VerlaufPanel).zeigen(titel, auftraege, fehler)
        # Der Verlauf kommt im Takt - gemeldet wird nur, wenn sich etwas aendert.
        if fehler and fehler != self._verlauf_fehler:
            self._schreibe_log(t("log.history_failed", name=titel, fehler=fehler), "warning")
        self._verlauf_fehler = fehler

    # -- Gespraech und Recap ---------------------------------------------

    def _gespraech_waehlen(self, agent: Agent | None, titel: str = "") -> None:
        """Stellt das Mitlesen auf eine andere Sitzung um, wenn es eine andere ist."""
        sitzung = (agent.session_id, agent.rechner) if agent is not None else ("", "")
        if sitzung == (self._gespraech.session_id, self._gespraech.rechner):
            return
        self._gespraech = Gespraech(*sitzung)
        self._gespraech_zuletzt = 0.0
        self.query_one("#recap", RecapPanel).zeigen(Recap())
        if agent is not None:
            self.query_one("#verlauf", VerlaufPanel).gespraech_zeigen(titel, self._gespraech)
            self._gespraech_takt()

    def _gespraech_takt(self) -> None:
        """Fragt nach Neuem, solange der Verlauf zu sehen ist."""
        agent = self._gewaehlt
        if agent is None or not agent.session_id or self._gespraech_laeuft:
            return
        if self.query_one("#bereiche", TabbedContent).active != "tab-agenten":
            return
        hier = agent.rechner.upper() == self._bestand.rechner.upper()
        pause = 0.0 if hier else MITLESEN_FERN_S
        if time.monotonic() - self._gespraech_zuletzt < pause and self._gespraech_zuletzt:
            return
        self._gespraech_laeuft = True
        self.gespraech_laden(agent, "" if hier else agent.rechner, self._gespraech.ende, None)

    @work(thread=True, group="gespraech")
    def gespraech_laden(
        self, agent: Agent, rechner: str, ab: int | None, vor: int | None
    ) -> None:
        abschnitt = self._quelle.gespraech(agent.session_id, rechner=rechner, ab=ab, vor=vor)
        self.call_from_thread(self._gespraech_uebernehmen, agent, abschnitt, vor is not None)

    def _gespraech_uebernehmen(self, agent: Agent, abschnitt: Abschnitt, davor: bool) -> None:
        self._gespraech_laeuft = False
        gewaehlt = self._gewaehlt
        stand = self._gespraech
        if gewaehlt is None or (agent.session_id, agent.rechner) != (
            stand.session_id, stand.rechner
        ):
            self._gespraech_takt()  # Inzwischen ist eine andere Sitzung gewaehlt.
            return
        self._gespraech_zuletzt = time.monotonic()
        panel = self.query_one("#verlauf", VerlaufPanel)
        if davor:
            geaendert = stand.voranstellen(abschnitt)
        else:
            geaendert = stand.uebernehmen(abschnitt)
            if panel.am_ende:
                stand.kuerzen()
        if not geaendert:
            return
        titel = self.query_one("#agenten", AgentenTabelle).beschriftung(gewaehlt)
        panel.gespraech_zeigen(titel, stand)
        self.query_one("#recap", RecapPanel).zeigen(recap(stand.eintraege))

    def on_verlauf_panel_fruehere_gewuenscht(self) -> None:
        agent = self._gewaehlt
        if agent is None or self._gespraech_laeuft or not self._gespraech.fruehere:
            return
        self._gespraech_laeuft = True
        hier = agent.rechner.upper() == self._bestand.rechner.upper()
        self.gespraech_laden(agent, "" if hier else agent.rechner, None, self._gespraech.anfang)

    def on_recap_panel_umgeschaltet(self, ereignis: RecapPanel.Umgeschaltet) -> None:
        self._merken({"recap_offen": ereignis.offen})

    # -- Ereignisse -----------------------------------------------------

    def on_agenten_tabelle_ausgewaehlt(self, ereignis: AgentenTabelle.Ausgewaehlt) -> None:
        self._auswahl_uebernehmen(ereignis.agent)

    def _auswahl_uebernehmen(self, agent: Agent | None) -> None:
        """Stellt Eingabefeld und Verlauf auf den Gewaehlten ein, oder auf niemanden."""
        vorher = self._gewaehlt
        self._gewaehlt = agent
        try:
            eingabe = self.query_one("#eingabe", Input)
            knopf = self.query_one("#senden", Button)
        except NoMatches:
            # Beim Beenden kann eine Auswahl-Nachricht noch ankommen, wenn der
            # Bildschirm schon abgebaut ist - belegt in der CI (windows-latest,
            # Python 3.12) am 15.09.2026. Dann gibt es nichts mehr zu fuellen.
            return

        # An die eigene Sitzung wird nichts gesendet: der Auftrag laege im
        # Eingang genau der Sitzung, die ihn gerade abschickt. Der Verlauf
        # bleibt trotzdem sichtbar, er ist ja der eigene.
        #
        # Ist der Gewaehlte verschwunden, bleibt ein angefangener Text stehen und
        # das Feld offen. Gesperrt verloere es den Fokus, und die naechsten
        # Buchstaben waeren Tastenbefehle - "n" startete einen Agenten.
        gesperrt = agent.selbst if agent is not None else not (eingabe.value or eingabe.has_focus)
        self.query_one("#eingabe-zeile", ClearableInput).set_disabled(gesperrt)
        knopf.disabled = gesperrt

        if agent is None:
            eingabe.placeholder = t("chat.placeholder_none")
            eingabe.border_title = woertlich(t("chat.to_nobody")) if not gesperrt else ""
            if vorher is not None:
                self.query_one("#verlauf", VerlaufPanel).leeren(t("chat.none_selected"))
            self._gespraech_waehlen(None)
        else:
            # Beschriftung statt blossem Namen: bei zwei gleichnamigen Agenten
            # steht hier "Petra@SENZA", sonst saehe das Feld fuer beide gleich
            # aus - und man wuesste beim Tippen nicht, wen man anschreibt.
            beschriftung = self.query_one("#agenten", AgentenTabelle).beschriftung(agent)
            eingabe.placeholder = (
                t("chat.placeholder_self")
                if agent.selbst
                else t("chat.placeholder", name=beschriftung)
            )
            # Im Rahmen des Felds: der Platzhalter verschwindet beim ersten Buchstaben,
            # und genau dann muss man noch sehen, an wen es geht.
            eingabe.border_title = (
                "" if agent.selbst else woertlich(t("chat.to", name=beschriftung))
            )
            self._gespraech_waehlen(agent, beschriftung)
            self.verlauf_laden(agent)
        self.refresh_bindings()

    def on_button_pressed(self, ereignis: Button.Pressed) -> None:
        kennung = ereignis.button.id or ""
        if kennung == "senden":
            self._senden()
            return
        if kennung.startswith("quick-"):
            self._schnellbefehl(kennung.removeprefix("quick-"))

    def _schnellbefehl(self, schluessel: str) -> None:
        """Legt einen vorformulierten Text ins Eingabefeld."""
        eingabe = self.query_one("#eingabe", Input)
        if eingabe.disabled:
            self.notify(t("notify.select_agent"), severity="warning")
            return
        entwurf = eingabe.value.strip()
        if entwurf and entwurf not in {_schnelltext(s) for s in SCHNELLBEFEHLE}:
            self.notify(t("notify.draft_kept"), severity="warning")
            self.set_focus(eingabe)
            return
        eingabe.value = _schnelltext(schluessel)
        self.set_focus(eingabe)

    # -- Tabelle: Doppelklick und Kontextmenue --------------------------

    def on_agenten_tabelle_aufgerufen(self, ereignis: AgentenTabelle.Aufgerufen) -> None:
        self._detail_zeigen(ereignis.agent)

    def _detail_zeigen(self, agent: Agent) -> None:
        from chatterdome.tui.screens.detail_screen import DetailScreen

        self._menue_ziel = agent
        self.push_screen(DetailScreen(agent), callback=self._detail_geschlossen)

    def _detail_geschlossen(self, aktion: str | None) -> None:
        agent = self._menue_ziel
        if aktion is None or agent is None:
            return
        if aktion == "senden" and self._waehle(agent):
            self.set_focus(self.query_one("#eingabe", Input))
        elif aktion == "kopieren":
            self._angaben_kopieren(agent)

    def on_agenten_tabelle_menue_gewuenscht(self, ereignis: AgentenTabelle.MenueGewuenscht) -> None:
        from textual_widgets import ContextMenuItem

        from chatterdome.tui.widgets.farbmenue import FarbMenue

        agent = ereignis.agent
        roast = agent.session_id in self._eigenleben
        self._menue_ziel = agent
        hier = agent.rechner.upper() == self._bestand.rechner.upper()
        eintraege = [
            ContextMenuItem("details", t("menu.details")),
            ContextMenuItem("senden", t("menu.send"), enabled=not agent.selbst),
            ContextMenuItem("report", t("menu.report"), enabled=not agent.selbst),
            ContextMenuItem.separator(),
            ContextMenuItem("kopiere_name", t("menu.copy_name")),
            ContextMenuItem("kopiere_id", t("menu.copy_id"), enabled=bool(agent.session_id)),
            ContextMenuItem(
                "ordner", _nur_hier(t("menu.open_dir"), hier), enabled=hier and bool(agent.cwd)
            ),
            ContextMenuItem("neu_laden", t("menu.reload")),
            ContextMenuItem(
                "beobachten",
                t("menu.watch_off") if kennung(agent) in self._beobachtet else t("menu.watch_on"),
            ),
            ContextMenuItem(
                "eigenleben",
                t("menu.wit_off") if roast else t("menu.wit_on"),
                enabled=not agent.selbst and agent.erreichbar and bool(agent.session_id),
            ),
            ContextMenuItem.separator(),
            ContextMenuItem("bild", t("menu.screenshot")),
            ContextMenuItem("nur_host", t("menu.filter_host")),
            ContextMenuItem("update", t("menu.update")),
            ContextMenuItem.separator(),
            ContextMenuItem(
                "neue_sitzung",
                _nur_hier(t("menu.new_here"), hier),
                enabled=hier and bool(agent.cwd),
            ),
            ContextMenuItem(
                "neue_roast_sitzung",
                _nur_hier(t("menu.new_wit_here"), hier),
                enabled=hier and bool(agent.cwd),
            ),
            ContextMenuItem.separator(),
            ContextMenuItem("neustart", t("menu.restart"), enabled=bool(agent.session_id)),
            ContextMenuItem("stop", _nur_hier(t("menu.stop"), hier), enabled=hier),
        ]
        self.push_screen(
            FarbMenue(eintraege, at=ereignis.bei, farben={
                # Eingeschaltet als Flaeche, sonst nur als Schrift.
                "eigenleben": f"bold #10161c on {ROAST_FARBE}" if roast else ROAST_FARBE,
            }),
            callback=self._menue_gewaehlt,
        )

    def on_agenten_tabelle_freie_flaeche(self, ereignis: AgentenTabelle.FreieFlaeche) -> None:
        from textual_widgets import ContextMenuItem, ContextMenuScreen

        self.push_screen(
            ContextMenuScreen([
                ContextMenuItem("normal", t("menu.new")),
                ContextMenuItem("roast", t("menu.new_wit")),
            ], at=ereignis.bei),
            callback=self._freie_flaeche_gewaehlt,
        )

    def _freie_flaeche_gewaehlt(self, auswahl: str | None) -> None:
        if auswahl is not None:
            self._sitzung_starten(roast=auswahl == "roast")

    def _menue_gewaehlt(self, auswahl: str | None) -> None:
        agent = self._menue_ziel
        if auswahl is None or agent is None:
            return
        if auswahl == "details":
            self._detail_zeigen(agent)
        elif auswahl == "senden":
            if self._waehle(agent):
                self.set_focus(self.query_one("#eingabe", Input))
        elif auswahl == "report":
            if self._waehle(agent):
                self._schnellbefehl("status")
        elif auswahl == "beobachten":
            self._beobachten_umschalten(agent)
        elif auswahl == "eigenleben":
            self._eigenleben_umschalten(agent)
        elif auswahl == "kopiere_name":
            self._in_zwischenablage(agent.name)
        elif auswahl == "kopiere_id":
            self._in_zwischenablage(agent.session_id)
        elif auswahl == "ordner":
            self._ordner_oeffnen(agent)
        elif auswahl == "neu_laden":
            self._waehle(agent)
        elif auswahl == "bild":
            self._bild_holen(agent.rechner)
        elif auswahl == "nur_host":
            self.query_one("#agenten", AgentenTabelle).setze_filter(agent.rechner)
        elif auswahl == "update":
            self._update_starten(agent.rechner)
        elif auswahl in {"neue_sitzung", "neue_roast_sitzung"}:
            self._sitzung_starten(agent.cwd, roast=auswahl == "neue_roast_sitzung")
        elif auswahl == "neustart":
            self._neustart_fragen(agent)
        elif auswahl == "stop":
            self._stop_fragen(agent)

    def _in_zwischenablage(self, text: str) -> None:
        if not text:
            return
        self.copy_to_clipboard(text)
        self.notify(t("notify.copied"))

    # -- Verlauf: Kontextmenue ------------------------------------------

    def on_verlauf_panel_menue_gewuenscht(self, ereignis: VerlaufPanel.MenueGewuenscht) -> None:
        from textual_widgets import ContextMenuItem, ContextMenuScreen

        panel = self.query_one("#verlauf", VerlaufPanel)
        self._verlauf_blase = ereignis.blase
        hat_blase = ereignis.blase is not None
        hat_auftrag = ereignis.blase is not None and bool(ereignis.blase.auftrag_id)
        hat_inhalt = bool(panel.sichtbarer_text())
        eintraege = [
            ContextMenuItem("blase_kopieren", t("menu.chat.copy_entry"), enabled=hat_blase),
            ContextMenuItem("auftrag_id", t("menu.chat.copy_id"), enabled=hat_auftrag),
            ContextMenuItem.separator(),
            ContextMenuItem("alles_kopieren", t("menu.chat.copy_all"), enabled=hat_inhalt),
            ContextMenuItem("speichern", t("menu.chat.save"), enabled=hat_inhalt),
            ContextMenuItem.separator(),
            ContextMenuItem("leeren", t("menu.chat.clear"), enabled=hat_inhalt),
            ContextMenuItem(
                "alles_zeigen", t("menu.chat.restore"), enabled=panel.etwas_ausgeblendet
            ),
        ]
        self.push_screen(
            ContextMenuScreen(eintraege, at=ereignis.position),
            callback=self._verlauf_menue_gewaehlt,
        )

    def _verlauf_menue_gewaehlt(self, auswahl: str | None) -> None:
        if auswahl is None:
            return
        panel = self.query_one("#verlauf", VerlaufPanel)
        blase = self._verlauf_blase
        if auswahl == "blase_kopieren" and blase is not None:
            self._in_zwischenablage(blase.klartext)
        elif auswahl == "auftrag_id" and blase is not None:
            self._in_zwischenablage(blase.auftrag_id)
        elif auswahl == "alles_kopieren":
            self._in_zwischenablage(panel.sichtbarer_text())
        elif auswahl == "speichern":
            self._verlauf_speichern(panel)
        elif auswahl == "leeren":
            panel.ansicht_leeren()
        elif auswahl == "alles_zeigen":
            panel.alles_zeigen()

    def _verlauf_speichern(self, panel: VerlaufPanel) -> None:
        """Fragt nach einem Ziel und schreibt den sichtbaren Verlauf dorthin."""
        from textual_fspicker import FileSave, Filters

        if not panel.sichtbarer_text():
            return
        self.push_screen(
            FileSave(
                location=self._letzter_speicherort,
                default_file=panel.vorschlagsname(),
                title=t("save.title"),
                save_button=t("save.button"),
                cancel_button=t("save.cancel"),
                filters=Filters(
                    (t("save.filter_text"), lambda p: p.suffix.lower() == ".txt"),
                    (t("save.filter_all"), lambda _p: True),
                ),
            ),
            callback=self._verlauf_datei_gewaehlt,
        )

    def _verlauf_datei_gewaehlt(self, ziel: Path | None) -> None:
        if ziel is None:
            return
        panel = self.query_one("#verlauf", VerlaufPanel)
        try:
            # newline="\n": sonst macht Windows CRLF daraus, und die Datei
            # sieht auf jedem anderen Rechner falsch aus.
            ziel.write_text(f"{panel.sichtbarer_text()}\n", encoding="utf-8", newline="\n")
        except OSError as fehler:
            # markup=False: der Pfad ist Fremdtext, eine eckige Klammer darin
            # wuerde rich als Auszeichnung lesen.
            self.notify(str(fehler), severity="error")
            return
        self._letzter_speicherort = str(ziel.parent)
        self.notify(t("notify.saved", pfad=str(ziel)))

    def _angaben_kopieren(self, agent: Agent) -> None:
        zeilen = [
            f"{agent.name} ({agent.rechner})",
            f"{t('col.state')}: {agent.status}",
            f"{t('detail.model')}: {agent.modell or '-'}",
            f"{t('detail.claude')}: {agent.version or '-'}",
            f"{t('detail.system')}: {agent.system or '-'}",
            f"{t('detail.dir')}: {agent.cwd or '-'}",
            f"{t('detail.context')}: {agent.kontext}",
            f"{t('detail.tokens')}: {agent.tokens}",
            f"{t('detail.session_id')}: {agent.session_id or '-'}",
        ]
        self._in_zwischenablage("\n".join(zeilen))

    def _ordner_oeffnen(self, agent: Agent) -> None:
        if not agent.cwd:
            self.notify(t("notify.no_dir"), severity="warning")
            return
        if agent.rechner.upper() != self._bestand.rechner.upper():
            self.notify(
                t("notify.remote_dir", name=agent.name, rechner=agent.rechner),
                severity="warning",
            )
            return
        if self._demo_gesperrt():
            return
        # Nicht ueber den Link-Mixin: der kennt nur bereits registrierte
        # Ziele. Hier ist der Pfad direkt bekannt.
        with contextlib.suppress(Exception):
            oeffne_ordner(agent.cwd)

    def on_input_submitted(self, ereignis: Input.Submitted) -> None:
        if ereignis.input.id == "eingabe":
            self._senden()

    # -- Aktionen -------------------------------------------------------

    def _senden(self) -> None:
        if self._gewaehlt is None:
            self.notify(t("notify.select_agent"), severity="warning")
            return
        if self._gewaehlt.selbst:
            # Zweiter Riegel neben dem gesperrten Feld - erreichbar bliebe
            # der Weg sonst ueber die Eingabetaste.
            self.notify(t("chat.placeholder_self"), severity="warning")
            return
        eingabe = self.query_one("#eingabe", Input)
        text = eingabe.value.strip()
        if not text:
            self.notify(t("notify.no_text"), severity="warning")
            return
        # Der Text bleibt stehen, bis er angekommen ist. Ein zweites Enter in der
        # Zwischenzeit darf ihn nicht doppelt schicken.
        ziel = self._gewaehlt
        if (kennung(ziel), text) in self._unterwegs:
            return
        self._unterwegs.add((kennung(ziel), text))
        self._auftrag_ablegen(ziel, text)

    @work(thread=True, group="senden")
    def _auftrag_ablegen(self, ziel: Agent, text: str) -> None:
        # Rechner UND Absender mitgeben: der Rechner spart dem Bus die
        # Mesh-Suche, der Absender ist noetig, weil diese Oberflaeche keine
        # Claude-Sitzung ist - ohne ihn stand in jedem Auftrag "unbekannt".
        fehler = self._quelle.senden(
            ziel.name, text, quittung=True, host=ziel.rechner, von=ABSENDER)
        self.call_from_thread(self._senden_fertig, ziel, text, fehler)

    def _senden_fertig(self, ziel: Agent, text: str, fehler: str) -> None:
        name = ziel.name
        self._unterwegs.discard((kennung(ziel), text))
        if fehler:
            self._schreibe_log(t("log.send_failed", name=name, fehler=fehler), "error")
            self.notify(fehler, severity="error")
            return
        self._schreibe_log(t("log.sent", name=name), "success")
        # Nur leeren, was abgeschickt wurde - nicht, was seitdem getippt ist.
        eingabe = self.query_one("#eingabe", Input)
        gewaehlt = self._gewaehlt
        if eingabe.value.strip() == text and (
            gewaehlt is None or kennung(gewaehlt) == kennung(ziel)
        ):
            eingabe.value = ""
        # Den Agenten laden, nicht seinen Namen: der Verlauf haengt an der
        # Sitzung. Hier stand bis zum 16.09.2026 der Name, und der Worker
        # starb mit AttributeError, sobald ein Auftrag abgelegt war.
        if self._gewaehlt is not None:
            self.verlauf_laden(self._gewaehlt)
        self.aktualisieren()

    # -- Bildschirmfoto -------------------------------------------------

    def action_bildschirmfoto(self) -> None:
        """Nimmt den Bildschirm auf - vom gewaehlten Agenten, sonst von hier.

        Ohne Auswahl ist der eigene Rechner das Naheliegende: das Bild soll
        zeigen, was gerade zu sehen ist, und nicht nichts.
        """
        agent = self._gewaehlt
        rechner = agent.rechner if agent is not None else self._bestand.rechner
        if not rechner:
            # Vor der ersten Abfrage ist noch kein Rechnername bekannt.
            self.notify(t("notify.no_host"), severity="warning")
            return
        self._bild_holen(rechner)

    def _bild_holen(self, rechner: str) -> None:
        """Stoesst die Aufnahme an. Der eigene Rechner braucht kein Ziel."""
        eigener = rechner.upper() == self._bestand.rechner.upper()
        self.notify(t("notify.shot_running", rechner=rechner))
        self._bild_aufnehmen("" if eigener else rechner, rechner)

    @work(thread=True, exclusive=True, group="bild")
    def _bild_aufnehmen(self, ziel: str, anzeige: str) -> None:
        pfad, fehler = self._quelle.bildschirmfoto(ziel)
        self.call_from_thread(self._bild_fertig, pfad, fehler, anzeige)

    def _bild_fertig(self, pfad: str, fehler: str, rechner: str) -> None:
        if fehler or not pfad:
            self._schreibe_log(t("log.shot_failed", rechner=rechner, fehler=fehler), "error")
            self.notify(
                fehler or t("log.shot_failed", rechner=rechner, fehler="-"), severity="error"
            )
            return
        from chatterdome.tui.screens.bild_screen import BildScreen

        self._bild_rechner = rechner
        self._bild_pfad = pfad
        self.push_screen(BildScreen(pfad, rechner), callback=self._bild_geschlossen)

    def _bild_geschlossen(self, aktion: str | None) -> None:
        if aktion == "neu":
            self._bild_holen(self._bild_rechner)
        elif aktion == "kopieren":
            self._in_zwischenablage(self._bild_pfad)

    # -- Rundruf --------------------------------------------------------

    def action_broadcast(self) -> None:
        """Oeffnet den Dialog fuer eine Nachricht an alle Agenten."""
        from chatterdome.tui.screens.rundruf_screen import RundrufScreen

        if not [a for a in self._bestand.agenten if not a.selbst]:
            self.notify(t("broadcast.nobody"), severity="warning")
            return
        self.push_screen(
            RundrufScreen(self._bestand.agenten, self._reserviert, self._rundruf_entwurf),
            callback=self._rundruf_abgeschickt,
        )

    def _rundruf_abgeschickt(self, ergebnis: Any | None) -> None:
        if ergebnis is None:
            return
        ziele = [(a.name, a.rechner) for a in ergebnis.empfaenger]
        self.notify(t("broadcast.running", anzahl=len(ziele)))
        self._rundruf_senden(ergebnis.text, ziele)

    @work(thread=True, group="rundruf")
    def _rundruf_senden(self, text: str, ziele: list[tuple[str, str]]) -> None:
        """Schickt je Agent einen eigenen Auftrag.

        Nacheinander und nicht als ein Rundruf: der Rundruf des Bus bleibt
        bewusst auf dem eigenen Rechner, damit waeren alle anderen aussen vor.
        Je Agent ein Auftrag heisst ausserdem: eigene Kennung, eigener
        Eintrag im Verlauf, eigene Quittung.
        """
        fehler: list[str] = []
        for name, rechner in ziele:
            meldung = self._quelle.senden(name, text, quittung=True, host=rechner, von=ABSENDER)
            if meldung:
                fehler.append(f"{name}@{rechner.upper()}: {meldung}")
        self.call_from_thread(self._rundruf_fertig, text, len(ziele), fehler)

    def _rundruf_fertig(self, text: str, anzahl: int, fehler: list[str]) -> None:
        geglueckt = anzahl - len(fehler)
        # Kam er bei niemandem an, steht der Text beim naechsten Oeffnen wieder da.
        # Bei einem Teil nicht: ein zweiter Rundruf ginge auch an die anderen.
        self._rundruf_entwurf = "" if geglueckt else text
        stufe = "success" if not fehler else "warning" if geglueckt else "error"
        self._schreibe_log(t("log.broadcast", anzahl=geglueckt, gesamt=anzahl), stufe)
        for grund in fehler:
            self._schreibe_log(t("log.send_failed", name="", fehler=grund), "error")
        if fehler:
            self.notify(t("broadcast.partly", anzahl=geglueckt, gesamt=anzahl), severity="warning")
        self.aktualisieren()
        if self._gewaehlt is not None:
            self.verlauf_laden(self._gewaehlt)

    # -- Diskussion -----------------------------------------------------

    def on_diskussions_panel_starten(self, ereignis: DiskussionsPanel.Starten) -> None:
        """Das Formular im Reiter ist vollstaendig - Ablauf im Hintergrund starten."""
        self._diskussion_starten(ereignis.auftrag)

    def _diskussion_starten(self, auftrag: DiskussionsAuftrag) -> None:
        if self._diskussion_stopp is not None:
            return  # laeuft schon, der Knopf ist dann ohnehin verdeckt
        self._diskussion_stopp = threading.Event()
        self._laufende_diskussion = auftrag.diskussion
        self.query_one("#diskussion", DiskussionsPanel).beginnen(auftrag.diskussion, auftrag.neu)
        self._schreibe_log(t("log.discussion_note", text=auftrag.diskussion.thema))
        self._diskussion_ausfuehren(auftrag, self._diskussion_stopp)

    def on_diskussions_panel_anhalten(self, _ereignis: DiskussionsPanel.Anhalten) -> None:
        if self._diskussion_stopp is not None:
            self._diskussion_stopp.set()

    def _diskussion_abbrechen(self) -> None:
        """Beim Beenden: der Ablauf soll aufhoeren, statt den Prozess offen zu halten.

        Textual wartet am Ende auf laufende Threads. Der Moderator sieht das Zeichen
        beim naechsten Blick auf eine Antwort, schliesst seine Fenster und sichert.
        """
        self._beendet = True
        if self._diskussion_stopp is not None:
            self._diskussion_stopp.set()

    def on_diskussions_panel_oeffnen(self, ereignis: DiskussionsPanel.Oeffnen) -> None:
        """Eine gespeicherte Diskussion im Chat zeigen."""
        geladen = self._archiv.laden(ereignis.kennung)
        if geladen is None:
            self.notify(t("discussion.archive_missing"), severity="warning")
            return
        diskussion, protokoll = geladen
        self.query_one("#diskussion", DiskussionsPanel).zeigen(diskussion, protokoll)

    def on_diskussions_panel_fortsetzen(self, ereignis: DiskussionsPanel.Fortsetzen) -> None:
        """Weitere Runden. Die Diskussion kommt frisch aus dem Archiv, nicht aus der Anzeige.

        Wer nicht mehr laeuft, wird unter seinem Namen neu gestartet - frische
        Agenten schliesst der Ablauf am Ende ja wieder.
        """
        geladen = self._archiv.laden(ereignis.diskussion.kennung)
        if geladen is None:
            self.notify(t("discussion.archive_missing"), severity="warning")
            return
        diskussion, protokoll = geladen
        diskussion.runden = diskussion.gespielte_runden + ereignis.runden
        diskussion.modell = ereignis.modell
        diskussion.ohne_kontext = not ereignis.mit_kontext
        diskussion.ende = ""
        diskussion.zusammenfassung = ""
        hinweis_anhaengen(diskussion, ereignis.hinweis)
        # Name UND Rechner: eine Petra auf einem anderen Rechner ist eine andere.
        eigener = self._bestand.rechner.upper()
        laufend = {
            (a.name.lower(), a.rechner.upper())
            for a in self._bestand.agenten if a.erreichbar and not a.selbst
        }
        wieder = [
            x for x in diskussion.teilnehmer
            if (x.name.lower(), x.rechner.upper() or eigener) not in laufend
        ]
        fern = [f"{x.name}@{x.rechner.upper()}" for x in wieder
                if x.rechner and x.rechner.upper() != eigener]
        if fern:
            # Ein Fenster geht nur hier auf. Ohne die Absage wartete jede Runde die
            # volle Frist auf jemanden, der nicht da ist.
            self.notify(t("discussion.remote_gone", namen=", ".join(fern)), severity="warning")
            return
        if self._diskussion_stopp is not None:
            return
        self._diskussion_starten(DiskussionsAuftrag(
            diskussion=diskussion, ohne_kontext=diskussion.ohne_kontext,
            wiederbeleben=wieder, protokoll=protokoll or ereignis.protokoll,
        ))
        self.query_one("#diskussion", DiskussionsPanel).fortsetzen_angenommen()

    def on_diskussions_panel_archiv_menue(self, ereignis: DiskussionsPanel.ArchivMenue) -> None:
        """Kontextmenue einer gespeicherten Diskussion."""
        from textual_widgets import ContextMenuItem, ContextMenuScreen

        geladen = self._archiv.laden(ereignis.kennung)
        if geladen is None:
            self.notify(t("discussion.archive_missing"), severity="warning")
            return
        protokoll = geladen[1]
        self._archiv_ziel = ereignis.kennung
        laeuft = self._diskussion_stopp is not None
        eintraege = [
            ContextMenuItem("zeigen", t("discussion.menu_show")),
            ContextMenuItem("fortsetzen", t("discussion.menu_continue"), enabled=not laeuft),
            ContextMenuItem("vorlage", t("discussion.menu_template"), enabled=not laeuft),
            ContextMenuItem.separator(),
            ContextMenuItem("protokoll", t("discussion.menu_open_log"), enabled=bool(protokoll)),
            ContextMenuItem("pfad", t("discussion.menu_copy_log"), enabled=bool(protokoll)),
            ContextMenuItem.separator(),
            ContextMenuItem("loeschen", t("discussion.menu_delete"), enabled=not laeuft),
        ]
        self.push_screen(ContextMenuScreen(eintraege, at=ereignis.bei),
                         callback=self._archiv_menue_gewaehlt)

    def _archiv_menue_gewaehlt(self, auswahl: str | None) -> None:
        kennung = self._archiv_ziel
        geladen = self._archiv.laden(kennung) if auswahl else None
        if geladen is None:
            return
        diskussion, protokoll = geladen
        panel = self.query_one("#diskussion", DiskussionsPanel)
        if auswahl in ("zeigen", "fortsetzen"):
            panel.zeigen(diskussion, protokoll)
            if auswahl == "fortsetzen":
                panel.fortsetzen_vorbereiten()
        elif auswahl == "vorlage":
            panel.vorlage(diskussion)
        elif auswahl == "protokoll":
            self._oeffne_ziel(protokoll)
        elif auswahl == "pfad":
            self._in_zwischenablage(protokoll)
        elif auswahl == "loeschen":
            from chatterdome.tui.screens.bestaetigung_screen import BestaetigungScreen

            self.push_screen(
                BestaetigungScreen(
                    titel=t("discussion.delete_title"),
                    text=t("discussion.delete_text", thema=diskussion.thema[:80]),
                    aktion=t("confirm.btn_delete"),
                ),
                callback=self._archiv_loeschen_bestaetigt,
            )

    def on_diskussions_panel_zusammenfassung_menue(
        self, ereignis: DiskussionsPanel.ZusammenfassungMenue
    ) -> None:
        """Kontextmenue ueber der Zusammenfassung: kopieren und exportieren."""
        from textual_widgets import ContextMenuItem, ContextMenuScreen

        panel = self.query_one("#diskussion", DiskussionsPanel)
        if panel.diskussion is None:
            return
        protokoll = panel.protokoll
        eintraege = [
            ContextMenuItem("kopieren", t("discussion.menu_copy_summary")),
            ContextMenuItem("alles_kopieren", t("discussion.menu_copy_all")),
            ContextMenuItem.separator(),
            ContextMenuItem("speichern", t("discussion.menu_save_summary")),
            ContextMenuItem("exportieren", t("discussion.menu_export")),
            ContextMenuItem.separator(),
            ContextMenuItem("protokoll", t("discussion.menu_open_log"), enabled=bool(protokoll)),
        ]
        self.push_screen(ContextMenuScreen(eintraege, at=ereignis.bei),
                         callback=self._zusammenfassung_menue_gewaehlt)

    def _zusammenfassung_menue_gewaehlt(self, auswahl: str | None) -> None:
        panel = self.query_one("#diskussion", DiskussionsPanel)
        diskussion = panel.diskussion
        if auswahl is None or diskussion is None:
            return
        # Kennung aus dem Archiv, sonst der Beginn - beides ist je Diskussion eindeutig.
        marke = str(diskussion.kennung) if diskussion.kennung else "".join(
            z for z in diskussion.beginn if z.isdigit())
        if auswahl == "kopieren":
            self._in_zwischenablage(diskussion.zusammenfassung)
        elif auswahl == "alles_kopieren":
            self._in_zwischenablage(als_markdown(diskussion))
        elif auswahl == "speichern":
            text = f"# {diskussion.thema}\n\n{diskussion.zusammenfassung}\n"
            self._markdown_speichern(text, f"zusammenfassung-{marke}.md")
        elif auswahl == "exportieren":
            self._markdown_speichern(als_markdown(diskussion), f"diskussion-{marke}.md")
        elif auswahl == "protokoll" and panel.protokoll:
            self._oeffne_ziel(panel.protokoll)

    def _markdown_speichern(self, text: str, vorschlag: str) -> None:
        """Fragt nach einem Ziel und schreibt den Text als Markdown dorthin."""
        from textual_fspicker import FileSave, Filters

        def gewaehlt(ziel: Path | None) -> None:
            if ziel is None:
                return
            try:
                ziel.write_text(text, encoding="utf-8", newline="\n")
            except OSError as fehler:
                self.notify(str(fehler), severity="error")
                return
            self._letzter_speicherort = str(ziel.parent)
            self.notify(t("notify.saved", pfad=str(ziel)))

        self.push_screen(
            FileSave(
                location=self._letzter_speicherort,
                default_file=vorschlag,
                title=t("discussion.save_title"),
                save_button=t("save.button"),
                cancel_button=t("save.cancel"),
                filters=Filters(
                    (t("save.filter_markdown"), lambda p: p.suffix.lower() == ".md"),
                    (t("save.filter_all"), lambda _p: True),
                ),
            ),
            callback=gewaehlt,
        )

    def _archiv_loeschen_bestaetigt(self, ja: bool | None) -> None:
        if not ja:
            return
        if self._archiv.loeschen(self._archiv_ziel):
            self.notify(t("discussion.deleted"))
        self._diskussionsarchiv_zeigen()

    def on_diskussions_panel_kennzahlen(self, _ereignis: DiskussionsPanel.Kennzahlen) -> None:
        self._statuszeile_fuer_reiter()

    def _statuszeile_fuer_reiter(self) -> None:
        """Im Reiter Diskussion zeigt die Statuszeile deren Stand, sonst den des Bus."""
        try:
            status = self.query_one("#status", StatusZeile)
        except NoMatches:
            # Beim Beenden kommt noch eine Nachricht der Diskussion an, wenn der
            # Bildschirm schon abgebaut ist, wie in _auswahl_uebernehmen.
            return
        aktiv = self.query_one("#bereiche", TabbedContent).active
        kennzahlen = None
        if aktiv == "tab-diskussion":
            kennzahlen = self.query_one("#diskussion", DiskussionsPanel).kennzahlen()
        if kennzahlen is None:
            status.diskussion_aus()
            return
        posten, protokoll = kennzahlen
        link = None
        if protokoll:
            link = (protokoll_name(protokoll),
                    f"app.open_link({self._verweis_nummer(protokoll)})")
        status.diskussion_zeigen(posten, link)

    def _diskussionsarchiv_zeigen(self) -> None:
        try:
            eintraege = self._archiv.liste()
        except sqlite3.Error as fehler:
            self._schreibe_log(t("log.discussion_archive_failed", grund=str(fehler)), "error")
            return
        self.query_one("#diskussion", DiskussionsPanel).archiv_setzen(eintraege)

    @work(thread=True, group="diskussion")
    def _diskussion_ausfuehren(self, auftrag: DiskussionsAuftrag, stopp: threading.Event) -> None:
        """Der ganze Ablauf in einem Thread - er blockiert Minuten.

        Ueber das Modul und nicht per Namensimport, damit ein Test den Ablauf
        ersetzen kann, ohne echte Fenster zu oeffnen.
        """
        from chatterdome import debatte_ablauf, demo_ablauf

        # Im Demo-Modus dieselbe Anzeige, aber ein Ablauf ohne Sitzungen und Modell.
        ablauf: Any = demo_ablauf if umgebung.demo() else debatte_ablauf
        panel = self.query_one("#diskussion", DiskussionsPanel)

        def melden(text: str) -> None:
            if text == debatte_ablauf.ZUSAMMENFASSUNG_LAEUFT:
                text = t("discussion.summary_pending")
            zeige(panel.meldung, text)

        def zeige(anzeige: Callable[..., None], *werte: Any) -> None:
            # Nach dem Beenden gibt es nichts mehr anzuzeigen, der Ablauf raeumt
            # trotzdem noch auf und meldet dabei.
            if self._beendet:
                return
            try:
                self.call_from_thread(anzeige, *werte)
            except Exception:
                if not self._beendet:
                    raise

        try:
            ergebnis = ablauf.ausfuehren(
                auftrag.diskussion, auftrag.neu,
                ohne_eigenen_kontext=auftrag.ohne_kontext,
                wiederbeleben=auftrag.wiederbeleben,
                melden=melden,
                beim_beitrag=lambda b: zeige(panel.beitrag, b),
                beim_wort=lambda r, runde: zeige(panel.redner, r.name, runde),
                beim_start=lambda d: zeige(panel.teilnehmer_bekannt, d),
                beim_verbrauch=lambda v: zeige(panel.verbrauch, v),
                beim_vorbereiten=lambda ts: zeige(panel.vorbereitung_beginnt, ts),
                stopp=stopp,
                quelle=(self._quelle if isinstance(self._quelle, LokaleQuelle) or umgebung.demo()
                        else None),
                archiv=self._archiv,
                protokoll=Path(auftrag.protokoll) if auftrag.protokoll else None,
            )
        except Exception as fehler:
            # Nicht weiterreichen: das beendete die Oberflaeche. Der Reiter blieb
            # vorher auf "laeuft" stehen, ohne Weg zurueck.
            with contextlib.suppress(Exception):
                absturz.absturz(fehler)
            zeige(self._diskussion_vorbei)
            zeige(self._diskussion_gescheitert, auftrag.diskussion,
                  f"{type(fehler).__name__}: {fehler}")
            return
        zeige(self._diskussion_vorbei)
        zeige(self._diskussion_fertig, ergebnis)

    def _diskussion_gescheitert(self, diskussion: Diskussion, grund: str) -> None:
        self._diskussionsarchiv_zeigen()
        self._schreibe_log(t("log.discussion_failed", grund=grund), "error")
        self.notify(grund, severity="error")
        self.query_one("#diskussion", DiskussionsPanel).fertig(diskussion, grund, "")

    def _diskussion_vorbei(self) -> None:
        self._diskussion_stopp = None
        self._laufende_diskussion = None

    def on_diskussions_panel_reinrufen(self, ereignis: DiskussionsPanel.Reinrufen) -> None:
        """Eine Nachricht in die laufende Diskussion - der naechste Redner bekommt sie."""
        diskussion = self._laufende_diskussion
        if diskussion is None:
            self.notify(t("discussion.shout_too_late"), severity="warning")
            return
        beitrag = hinweis_anhaengen(diskussion, ereignis.text)
        if beitrag is None:
            return
        panel = self.query_one("#diskussion", DiskussionsPanel)
        panel.zuruf_angenommen()
        panel.beitrag(beitrag)
        self._schreibe_log(t("log.discussion_shout", text=beitrag.text[:80]))

    def _diskussion_fertig(self, ergebnis: Any) -> None:
        panel = self.query_one("#diskussion", DiskussionsPanel)
        diskussion = ergebnis.diskussion
        self._diskussionsarchiv_zeigen()
        if ergebnis.fehler:
            # Brach es mittendrin ab, gibt es trotzdem ein Protokoll.
            pfad = str(ergebnis.protokoll) if ergebnis.protokoll else ""
            self._schreibe_log(
                t("log.discussion_aborted", grund=ergebnis.fehler, pfad=pfad) if pfad
                else t("log.discussion_failed", grund=ergebnis.fehler), "error")
            self.notify(ergebnis.fehler, severity="error")
            panel.fertig(diskussion, ergebnis.fehler, pfad)
            return
        pfad = str(ergebnis.protokoll)
        panel.fertig(diskussion, diskussion.ende, pfad)
        self._schreibe_log(t("log.discussion_done", ende=diskussion.ende, pfad=pfad), "success")
        self.aktualisieren()

    # -- Neustart -------------------------------------------------------

    def action_restart_agent(self) -> None:
        """Beendet den gewaehlten Agenten und setzt ihn sofort fort.

        Zweck ist der Versionswechsel: eine laufende Sitzung haelt ihre
        Claude-Version fest, ein Neustart holt die installierte. Mit
        ``--resume`` bleibt dabei das Gespraech erhalten, und weil die
        Sitzungskennung dieselbe bleibt, auch der Name.
        """
        if self._gewaehlt is None:
            self.notify(t("notify.select_agent"), severity="warning")
            return
        self._neustart_fragen(self._gewaehlt)

    def _neustart_fragen(self, agent: Agent) -> None:
        """Fragt nach. Der Agent geht als Wert mit, nicht als "der gerade gewaehlte".

        Bis zum 30.12.2026 traf es den Gewaehlten, und der konnte sich zwischen
        Menue und Bestaetigung geaendert haben.
        """
        from chatterdome.tui.screens.bestaetigung_screen import BestaetigungScreen

        if self._demo_gesperrt():
            return
        # Seit dem 14.08.2026 geht der Neustart auch ueber Rechnergrenzen: das
        # CLI des Zielrechners beendet die Sitzung und oeffnet das Fenster
        # dort. Von hier aus ginge beides nicht - "chatterdome stop" kennt kein
        # Ziel, und ein Fenster braucht den Desktop des anderen Rechners.
        if not agent.session_id:
            self.notify(t("notify.no_session"), severity="warning")
            return

        self.push_screen(
            BestaetigungScreen(
                titel=t("confirm.restart_title"),
                text=t("confirm.restart_text", name=agent.name),
                aktion=t("confirm.btn_restart"),
            ),
            callback=partial(self._neustart_bestaetigt, agent),
        )

    def _noch_da(self, agent: Agent) -> bool:
        """Ob unter dem Namen noch dieselbe Sitzung laeuft.

        ``stop`` kennt nur Namen. Traegt den inzwischen eine andere Sitzung, traefe
        es die - dann lieber gar nichts tun und es sagen.
        """
        if any(kennung(a) == kennung(agent) and a.session_id == agent.session_id
               for a in self._bestand.agenten):
            return True
        self.notify(t("notify.agent_gone", name=agent.name), severity="warning")
        return False

    def _neustart_bestaetigt(self, agent: Agent, ja: bool | None) -> None:
        if ja and self._noch_da(agent):
            self._neustart_ausfuehren(agent.name, agent.session_id, agent.cwd, agent.rechner)

    @work(thread=True, group="neustart")
    def _neustart_ausfuehren(self, name: str, session_id: str, cwd: str, rechner: str = "") -> None:
        from chatterdome.tui.starter import starte_resume

        # Auf einem anderen Rechner macht das dortige CLI beides in einem Zug -
        # von hier aus laesst sich dort kein Fenster oeffnen.
        if rechner and rechner.upper() != self._bestand.rechner.upper():
            fehler = self._quelle.neustarten_fern(rechner, session_id, cwd)
            self.call_from_thread(self._neustart_fertig, name, fehler)
            return

        fehler = self._quelle.stoppen(name)
        if fehler:
            self.call_from_thread(self._neustart_fertig, name, fehler)
            return
        if not self._sitzung_verschwunden(session_id):
            self.call_from_thread(
                self._neustart_fertig, name, t("restart.still_running", name=name)
            )
            return
        try:
            fehler = starte_resume(
                session_id, cwd, self._einstellungen.laden(), im_hintergrund=True)
        except OSError as ausnahme:
            fehler = str(ausnahme)
        self.call_from_thread(self._neustart_fertig, name, fehler)

    STERBEFRIST = 8.0
    """Wie lange nach dem Stop auf das Verschwinden der Sitzung gewartet wird."""

    def _sitzung_verschwunden(self, session_id: str) -> bool:
        """Wartet, bis die Sitzung wirklich aus der Liste ist.

        Hier stand ein festes ``time.sleep(1.5)``, und das war geraten. Wer
        das Fenster oeffnet, waehrend der alte Prozess noch lebt, bekommt ZWEI
        Prozesse auf einem Transkript - beide unter derselben Sitzungskennung
        und damit unter demselben Namen. Am 16.08.2026 auf senza genau so
        passiert (PID 1319787 und 3585570), dort ueber den fernen Weg, der
        gar nicht beendete. Der lokale Weg hatte dasselbe Loch, nur schmaler.

        Gefragt wird die Quelle, nicht die PID. Eine Nummer kann nach dem
        Ausstieg laengst neu vergeben sein, und ueber Rechnergrenzen hat die
        Oberflaeche ohnehin keinen Zugriff darauf. Wahr ist, was die
        Instanzliste sagt: solange die Sitzung dort steht, wird sie gefuehrt.

        Und nur eine VOLLSTAENDIGE Liste sagt etwas. Eine gescheiterte Abfrage
        liefert ebenfalls keine Sitzung, das ist aber kein Beleg.
        """
        ende = time.monotonic() + self.STERBEFRIST
        while True:
            bestand = self._quelle.bestand()
            if bestand.vollstaendig and not any(
                a.session_id == session_id for a in bestand.agenten
            ):
                return True
            if time.monotonic() >= ende:
                return False
            time.sleep(0.25)

    def _neustart_fertig(self, name: str, fehler: str) -> None:
        if fehler:
            self._schreibe_log(t("log.restart_failed", name=name, fehler=fehler), "error")
            self.notify(fehler, severity="error")
        else:
            self._schreibe_log(t("log.restarted", name=name), "success")
        self.set_timer(3.0, self.aktualisieren)
        self.set_timer(3.5, self.namen_laden)

    # -- Claude aktualisieren -------------------------------------------

    def _update_starten(self, rechner: str) -> None:
        """Aktualisiert Claude Code auf einem Rechner."""
        eigener = rechner.upper() == self._bestand.rechner.upper()
        verfahren = str(self._einstellungen.laden().get("update_verfahren", "claude"))
        self.notify(t("notify.update_running", rechner=rechner))
        self._schreibe_log(t("log.update_started", rechner=rechner, verfahren=verfahren))
        self._update_ausfuehren("" if eigener else rechner, rechner, verfahren)

    @work(thread=True, exclusive=True, group="update")
    def _update_ausfuehren(self, ziel: str, anzeige: str, verfahren: str) -> None:
        version, fehler = self._quelle.aktualisiere_claude(ziel, verfahren)
        self.call_from_thread(self._update_fertig, anzeige, version, fehler)

    def _update_fertig(self, rechner: str, version: str, fehler: str) -> None:
        if fehler:
            self._schreibe_log(t("log.update_failed", rechner=rechner, fehler=fehler), "error")
            self.notify(fehler, severity="error")
            return
        self._schreibe_log(t("log.updated", rechner=rechner, version=version or "?"), "success")
        self.notify(t("notify.updated", rechner=rechner, version=version or "?"))
        self.aktualisieren()

    def action_refresh(self) -> None:
        """Holt die Agenten neu und dazu, was der offene Reiter zeigt."""
        self.aktualisieren()
        laden: dict[str, Callable[[], object]] = {
            "tab-bus": self.bus_laden,
            "tab-statistik": self._statistik_neu,
            "tab-gedaechtnis": self.gedaechtnis_laden,
            "tab-suche": self.index_vorbereiten,
            "tab-diskussion": self._diskussionsarchiv_zeigen,
        }
        reiter = laden.get(self.query_one("#bereiche", TabbedContent).active)
        if reiter is not None:
            reiter()

    def action_show_usage(self) -> None:
        """Ermittelt den Verbrauch - einmalig, auf Zuruf.

        Bewusst kein Dauerzustand und keine Einstellung: der Operator liest
        dafuer jedes Transkript vollstaendig. Im Fuenf-Sekunden-Takt waere das
        Verschwendung, als einmalige Abfrage ist es die Wartezeit wert.
        """
        self.notify(t("notify.usage_running"))
        self.aktualisieren(tokens=True)

    def action_focus_filter(self) -> None:
        with contextlib.suppress(Exception):
            self.set_focus(self.query_one("#agenten-filter", Input))

    def action_toggle_local(self) -> None:
        self._nur_lokal = not self._nur_lokal
        self._merken({"nur_lokal": self._nur_lokal})
        self._schreibe_log(t("log.local_on") if self._nur_lokal else t("log.local_off"))
        self.aktualisieren()

    def action_toggle_log(self) -> None:
        panel = self.query_one("#log", LogPanel)
        panel.toggle()
        # Ausblenden meldet das Panel selbst, siehe on_log_panel_hidden.
        if not panel.has_class("-log-hidden"):
            self._log_sichtbar_merken(True)

    def on_log_panel_hidden(self, _ereignis: LogPanel.Hidden) -> None:
        """Ausgeblendet, ueber die Taste oder das Kontextmenue des Protokolls."""
        self._log_sichtbar_merken(False)

    def _log_sichtbar_merken(self, sichtbar: bool) -> None:
        self.query_one("#log-splitter", HorizontalSplitter).display = sichtbar
        self._merken({"log_sichtbar": sichtbar})

    def action_cycle_theme(self) -> None:
        namen = sorted(self.available_themes.keys())
        if not namen:
            return
        try:
            index = namen.index(self.theme)
        except ValueError:
            index = -1
        naechstes = namen[(index + 1) % len(namen)]
        self.theme = naechstes
        self.notify(t("notify.theme", name=THEME_DISPLAY_NAMES.get(naechstes, naechstes)))

    def watch_theme(self, theme_name: str) -> None:
        """Persistiert jede Theme-Aenderung, auch die aus der Befehlspalette."""
        if not hasattr(self, "_einstellungen"):
            return
        with contextlib.suppress(Exception):
            if self._einstellungen.laden().get("theme") != theme_name:
                self._merken({"theme": theme_name})
        self._theme_melden()

    def _theme_melden(self) -> None:
        """Schreibt das aktive Theme ins Protokoll.

        Textual zeigt nirgends an, welches Theme gerade laeuft - nach einem
        Neustart weiss man also nicht, was man vor sich hat. Der technische
        Name steht mit dabei, weil genau der in den Einstellungen und in der
        Befehlspalette auftaucht.
        """
        with contextlib.suppress(Exception):
            from textual_themes import THEME_DISPLAY_NAMES

            name = self.theme or ""
            anzeige = THEME_DISPLAY_NAMES.get(name, name)
            beschriftung = f"{anzeige} ({name})" if anzeige != name else name
            self._schreibe_log(t("log.theme_aktiv", name=beschriftung))

    async def action_quit(self) -> None:
        """Beendet die Oberflaeche - im Browser nicht.

        Im Browser beendete ``q`` die ganze Sitzung, und danach blieb nur
        Neuladen (Michaels Test am 15.09.2026). Das Schliessen des Tabs raeumt
        trotzdem ab: textual-serve schickt dann ``ExitApp``, und das laeuft an
        dieser Aktion vorbei.
        """
        if self.is_web:
            self.notify(t("notify.web_quit"))
            return
        self._diskussion_abbrechen()
        await super().action_quit()

    def action_show_about(self) -> None:
        self.push_screen(
            AboutScreen(
                app_name="chatterdome",
                version=__version__,
                author=__author__,
                release=__year__,
                description=t("about.description"),
                license="Apache-2.0",
                lang=current_language(),
                url="https://github.com/michaelblaess/chatterdome",
            )
        )

    def action_show_help(self) -> None:
        from chatterdome.tui.screens.hilfe_screen import HilfeScreen

        self.push_screen(HilfeScreen(self._keymap_ergebnis, self._keymap_stil, self._keymap_vim))

    def action_show_details(self) -> None:
        # Dasselbe wie Doppelklick und Kontextmenue, jetzt auch ueber d bzw. F6.
        if self._gewaehlt is not None:
            self._detail_zeigen(self._gewaehlt)

    def action_toggle_view(self) -> None:
        # Von einem anderen Reiter aus erst dorthin: eine Ansicht umzuschalten,
        # die man gerade nicht sieht, saehe aus, als sei nichts passiert.
        bereiche = self.query_one("#bereiche", TabbedContent)
        if bereiche.active != "tab-agenten":
            bereiche.active = "tab-agenten"
            return
        ansicht = self.query_one("#agenten", AgentenTabelle).ansicht_wechseln()
        self._merken({"agenten_ansicht": ansicht})

    def action_show_settings(self) -> None:
        self._einstellungen_oeffnen()

    def _einstellungen_oeffnen(self, reiter: str = "") -> None:
        from chatterdome.tui.screens.einstellungen_screen import EinstellungenScreen

        self.push_screen(
            EinstellungenScreen(
                self._einstellungen.laden(), lang=current_language(), reiter=reiter),
            callback=self._einstellungen_geschlossen,
        )

    def _einstellungen_geschlossen(self, werte: dict[str, Any] | None) -> None:
        if werte is None:
            return
        self._merken(werte)
        gespeichert = self._einstellungen.laden()
        if (
            dict(keymap.resolve(gespeichert).bindings) != dict(self._keymap_ergebnis.bindings)
            or keymap.vim_from_settings(gespeichert) != self._keymap_vim
        ):
            # Die Tasten werden beim Start gebunden - die neue Belegung gilt
            # erst ab dem naechsten Start, und das soll man erfahren.
            self.notify(t("notify.keymap_restart"))
        self._nur_lokal = bool(werte.get("nur_lokal", self._nur_lokal))
        self._hinweise_aus = self._abgeschaltete(gespeichert)
        self.sicherung_pruefen()
        takt = max(2, int(gespeichert.get("aktualisierung_sekunden", self._takt)))
        if takt != self._takt:
            self._takt = takt
            self._takte_starten()
        self.notify(t("notify.settings_saved"))
        self.aktualisieren()
        self.namen_laden()

    def action_stop_agent(self) -> None:
        if self._gewaehlt is None:
            self.notify(t("notify.select_agent"), severity="warning")
            return
        self._stop_fragen(self._gewaehlt)

    def _stop_fragen(self, agent: Agent) -> None:
        """Fragt nach, siehe ``_neustart_fragen``."""
        if agent.rechner.upper() != self._bestand.rechner.upper():
            self.notify(
                t("notify.remote_stop", name=agent.name, rechner=agent.rechner),
                severity="warning",
            )
            return
        from chatterdome.tui.screens.bestaetigung_screen import BestaetigungScreen

        self.push_screen(
            BestaetigungScreen(
                titel=t("confirm.stop_title"),
                text=t("confirm.stop_text", name=agent.name, rechner=agent.rechner),
                aktion=t("confirm.btn_stop"),
            ),
            callback=partial(self._stop_bestaetigt, agent),
        )

    def _stop_bestaetigt(self, agent: Agent, ja: bool | None) -> None:
        # Eigene Methode statt Lambda: der Worker gibt ein Worker-Objekt
        # zurueck, der Callback muss aber None liefern.
        if ja and self._noch_da(agent):
            self._stop_ausfuehren(agent.name)

    @work(thread=True, group="stop")
    def _stop_ausfuehren(self, name: str) -> None:
        fehler = self._quelle.stoppen(name)
        self.call_from_thread(self._stop_fertig, name, fehler)

    def _stop_fertig(self, name: str, fehler: str) -> None:
        if fehler:
            self._schreibe_log(t("log.stop_failed", name=name, fehler=fehler), "error")
            self.notify(fehler, severity="error")
        else:
            self._schreibe_log(t("log.stopped", name=name), "success")
        self.aktualisieren()
        self.namen_laden()

    def _demo_gesperrt(self) -> bool:
        """Im Demo-Modus sagen, dass es hier nichts zu starten oder zu oeffnen gibt."""
        if not umgebung.demo():
            return False
        self.notify(t("demo.not_available"), severity="warning")
        return True

    def _demo_thema_vorschlagen(self) -> None:
        """Legt das Thema der simulierten Diskussion schon ins Formular."""
        from chatterdome.kern.demo_texte import SKRIPT, sprache

        panel = self.query_one("#diskussion", DiskussionsPanel)
        panel.thema_vorschlagen(SKRIPT[sprache(current_language())].thema)

    def action_open_link(self, link_id: str) -> None:
        """Im Demo-Modus gesperrt: die Ziele waeren Dateien im Demo-Zuhause oder im Netz."""
        if self._demo_gesperrt():
            return
        super().action_open_link(link_id)

    def action_start_agent(self) -> None:
        self._sitzung_starten()

    def _sitzung_starten(self, ordner: str = "", *, roast: bool = False) -> None:
        """Oeffnet eine neue Sitzung im Terminal.

        :param ordner: Arbeitsverzeichnis, leer fuer das der Oberflaeche.
        :param roast: Die Sitzung bekommt die Regeln, sobald sie da ist.
        """
        if self._demo_gesperrt():
            return
        if ordner and not Path(ordner).is_dir():
            self._sitzung_geoeffnet("", roast, t("notify.dir_missing", ordner=ordner))
            return
        self.notify(t("notify.session_opening"))
        # Die Kennung vorgeben, sonst wuesste niemand, welche die neue ist.
        self._sitzung_oeffnen(ordner, str(uuid.uuid4()), roast)

    @work(thread=True, group="neue-sitzung")
    def _sitzung_oeffnen(self, ordner: str, sitzung: str, roast: bool) -> None:
        from chatterdome.tui.starter import starte_lokal

        try:
            # Die Einstellungen mitgeben: dort steht, welches Terminal genommen
            # wird und was darin vor Claude laufen soll.
            fehler = starte_lokal(
                verzeichnis=ordner,
                einstellungen=self._einstellungen.laden(),
                claude_argumente=["--session-id", sitzung],
                im_hintergrund=True,
            )
        except OSError as ausnahme:
            fehler = str(ausnahme)
        self.call_from_thread(self._sitzung_geoeffnet, sitzung, roast, fehler)

    def _sitzung_geoeffnet(self, sitzung: str, roast: bool, fehler: str) -> None:
        if fehler:
            self._schreibe_log(t("log.start_failed", fehler=fehler), "error")
            self.notify(fehler, severity="error")
            return
        self._erwartet[sitzung] = Erwartet(roast, time.monotonic())
        self._schreibe_log(t("log.session_started_wit" if roast else "log.session_started"),
                           "success")
        terminal = finde(str(self._einstellungen.laden().get("terminal", "")))
        if terminal is not None and not terminal.fenster:
            # Ohne Fenster sieht man vom Start nichts - also sagen, wo er laeuft.
            self.notify(t("notify.agent_in_tmux"))
            self._schreibe_log(t("notify.agent_in_tmux"))
        self.set_timer(NEUE_TAKT, self._nach_neuen_sehen)
        self.set_timer(3.5, self.namen_laden)

    def _nach_neuen_sehen(self) -> None:
        """Fragt oefter ab, solange eine gestartete Sitzung noch fehlt."""
        jetzt = time.monotonic()
        for sitzung, wartet in list(self._erwartet.items()):
            if jetzt - wartet.seit > NEUE_AUFGEBEN:
                del self._erwartet[sitzung]
            elif jetzt - wartet.seit > NEUE_FRIST and not wartet.gemeldet:
                # Im Hintergrund sieht niemand, dass Claude dort etwas fragt.
                self._erwartet[sitzung] = dataclasses.replace(wartet, gemeldet=True)
                self.notify(t("notify.session_silent"), severity="warning")
                self._schreibe_log(t("notify.session_silent"), "warning")
        if self._erwartet:
            if not self._laeuft:
                self.aktualisieren()
            self.set_timer(NEUE_TAKT, self._nach_neuen_sehen)

    def _neue_begruessen(self, bestand: Bestand) -> None:
        """Hebt gestartete Sitzungen hervor, sobald sie im Bestand stehen."""
        for agent in bestand.agenten:
            if not agent.name or agent.session_id not in self._erwartet:
                continue
            wartet = self._erwartet.pop(agent.session_id)
            self._neue.add(agent.session_id)
            self._neue_zeigen()
            self.set_timer(NEU_DAUER, partial(self._neu_vorbei, agent.session_id))
            # Wer gerade einen Auftrag tippt, behaelt seinen Empfaenger.
            if not self.query_one("#eingabe", Input).value:
                self.query_one("#agenten", AgentenTabelle).waehle(agent)
            if wartet.roast:
                # Der Inbox-Socket steht erst, wenn der SessionStart-Hook durch ist.
                self.set_timer(NEUE_TAKT, partial(self._roast_schicken, agent, True))

    def _neu_vorbei(self, sitzung: str) -> None:
        self._neue.discard(sitzung)
        self._neue_zeigen()

    def _neue_zeigen(self) -> None:
        self.query_one("#agenten", AgentenTabelle).neue_zeigen(self._neue)

    def _handle_exception(self, error: Exception) -> None:
        """Schreibt den Traceback auf Platte, bevor der Fehlerdialog laeuft.

        Der CrashGuard zeigt ihn nur im Dialog. Scheitert der beim Aufbau
        selbst, waere der Bericht verloren - und der naechste Absturz wieder
        so undiagnostizierbar wie der erste.
        """
        with contextlib.suppress(Exception):
            absturz.absturz(error)
        super()._handle_exception(error)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # Modale Dialoge sollen die App-Tasten nicht durchreichen.
        if len(self.screen_stack) > 1:
            return None
        if action in {"stop_agent", "restart_agent", "show_details"} and self._gewaehlt is None:
            return None
        return True

    # -- Hilfsmittel ----------------------------------------------------

    def _schreibe_log(self, zeile: str, stufe: str = "info") -> None:
        # Das LogPanel schreibt mit markup=True und ruft Text.from_markup auf -
        # eine eckige Klammer aus einer Fehlerausgabe reisst also die App um.
        # Keiner der eigenen Log-Texte enthaelt Auszeichnungen, deshalb darf
        # hier die ganze Zeile entschaerft werden. Siehe schutz.py.
        with contextlib.suppress(Exception):
            self.query_one("#log", LogPanel).write_log(self.linkify_urls(klartext(zeile)), stufe)
