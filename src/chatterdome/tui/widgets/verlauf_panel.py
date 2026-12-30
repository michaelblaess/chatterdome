"""Was in einer Sitzung zu lesen ist, von alt nach neu.

Zwei Quellen in einer Zeitachse: das Gespraech aus dem Transkript und die
Auftraege aus dem Bus. Die Auftraege tragen einen Zustand, weil zwischen Ablegen
und Quittung Zeit vergeht - im Transkript steht davon nichts.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from rich.console import Group, RenderableType
from rich.markdown import Markdown
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.events import Click
from textual.geometry import Size
from textual.message import Message
from textual.widgets import Static

from chatterdome.i18n import format_time, t
from chatterdome.kern.gespraech import Eintrag, Gespraech
from chatterdome.kern.gliederung import ETIKETT, gliedern
from chatterdome.kern.modelle import Auftrag
from chatterdome.kern.warten import OFFENE_ZUSTAENDE, dauer_kurz, warteanzeige

ZUSTAND_FARBE = {
    "submitted": "grey62",
    "working": "yellow",
    "input_required": "cyan",
    "completed": "green",
    "failed": "red",
    "cancelled": "red",
    "expired": "red",
}

QUITTUNG_SCHLUESSEL = {
    200: "receipt.200",
    202: "receipt.202",
    403: "receipt.403",
    408: "receipt.408",
    409: "receipt.409",
    410: "receipt.410",
    503: "receipt.503",
}
"""Quittungscodes auf Uebersetzungsschluessel.

Vorher standen die deutschen Woerter direkt hier - in der englischen Fassung
las man dann "200 erledigt". Codes bleiben Codes, ihre Bedeutung ist Text.
"""


@dataclass(frozen=True)
class Stueck:
    """Was eine Blase zeigen soll, bevor es sie gibt."""

    schluessel: str
    """Bleibt ueber alle Aktualisierungen gleich. Daran haengt, welche Blase stehen bleibt."""

    klasse: str
    zeit: str
    klartext: str
    stand: Hashable
    """Nur wenn er sich aendert, wird neu gezeichnet. Markdown zu setzen ist teuer."""

    bau: Callable[[], RenderableType]
    auftrag_id: str = ""


class Blase(Static):
    """Eine einzelne Verlaufsblase.

    Traegt ihren Auftrag und ihren Klartext mit sich, damit das Kontextmenue
    weiss, worauf es zeigt, und damit Kopieren ohne Rich-Auszeichnung geht.
    """

    def __init__(self, stueck: Stueck) -> None:
        super().__init__(stueck.bau(), classes=f"blase {stueck.klasse}")
        self.schluessel = stueck.schluessel
        self.auftrag_id = stueck.auftrag_id
        self.klartext = stueck.klartext
        self._stand = stueck.stand

    def setze(self, stueck: Stueck) -> bool:
        """Uebernimmt einen neuen Inhalt.

        :returns: Ob sich etwas geaendert hat.
        """
        if stueck.stand == self._stand:
            return False
        self._stand = stueck.stand
        self.klartext = stueck.klartext
        self.update(stueck.bau())
        return True


class Fruehere(Static):
    """Die Zeile ganz oben, solange davor noch etwas im Transkript steht."""


class VerlaufPanel(VerticalScroll):
    """Zeigt die Auftraege mit einem Agenten von alt nach neu."""

    class MenueGewuenscht(Message):
        """Rechtsklick im Verlauf.

        Das Panel baut das Menue NICHT selbst: welche Eintraege sinnvoll sind,
        haengt an Dingen, die die App kennt (Zwischenablage, Dateidialog).
        """

        def __init__(self, position: tuple[int, int], blase: Blase | None) -> None:
            super().__init__()
            self.position = position
            self.blase = blase
            """Die getroffene Blase, oder None bei einem Klick ins Leere."""

    class FruehereGewuenscht(Message):
        """Oben angekommen: die App soll den Abschnitt davor holen."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._partner = ""
        self._gespraech = Gespraech()
        self._sitzung = ""
        self._halt: tuple[Blase, int] | None = None
        """Blase und ihr Platz, solange darueber etwas eingefuegt wird."""

        self._folgt = True
        """Ob die Ansicht am Ende klebt. Erst Hochblaettern loest sie."""

        self._verborgen_bis = -1
        """Eintraege bis zu dieser Marke hat "Ansicht leeren" verborgen."""
        self._auftraege: list[Auftrag] = []
        self._blasen: list[Blase] = []
        """Was gerade steht. NICHT ueber children ermitteln: entfernte Blasen
        haengen dort noch, bis Textual sie abgebaut hat."""
        self._takt = 0
        """Zaehlt die Takte fuer die laufenden Punkte, siehe kern/warten.py."""

        self._ausgeblendet: set[str] = set()
        """Auftraege, die "Ansicht leeren" verborgen hat.

        Bewusst nur im Speicher und bewusst nur die Anzeige: der Bus ist
        append-only, und ein Verlauf, den man versehentlich loescht, ist der
        Nachweis fuer eine Quittung. Nach einem Neustart ist alles wieder da.
        """

    def compose(self) -> ComposeResult:
        yield Static(t("chat.none_selected"), classes="verlauf-hinweis", id="verlauf-hinweis")

    def leeren(self, hinweis: str) -> None:
        """Entfernt alle Blasen und zeigt stattdessen einen Hinweis."""
        self._partner = ""
        self._auftraege = []
        self._gespraech = Gespraech()
        self._hinweis_zeigen(hinweis)

    def _hinweis_zeigen(self, hinweis: str) -> None:
        """Raeumt alles ab und zeigt einen Hinweis. Er kann Fremdtext enthalten."""
        for kind in list(self.children):
            kind.remove()
        self._blasen = []
        self.mount(Static(hinweis, classes="verlauf-hinweis", markup=False))

    TAKT_S = 0.5
    """Wie schnell die Punkte laufen. Halbe Sekunde ist sichtbar, ohne zu flackern."""

    def on_mount(self) -> None:
        # Der Takt laeuft dauerhaft, das Neuzeichnen NICHT: _tick steigt sofort
        # wieder aus, wenn nichts offen ist. Ein Panel ohne offene Auftraege
        # kostet damit nichts ausser dem Weckruf selbst.
        # Als Attribut, nicht nur als Aufruf: ein Test muss den Takt anhalten
        # koennen. Ein spaeter zugewiesenes _tick greift NICHT - set_interval
        # bindet die Methode beim Mounten.
        self._punkte_timer = self.set_interval(self.TAKT_S, self._tick)

    def _tick(self) -> None:
        self._takt += 1
        if any(a.zustand in OFFENE_ZUSTAENDE for a in self._auftraege):
            self._neu_zeichnen()

    def zeigen(self, partner: str, auftraege: list[Auftrag], fehler: str = "") -> None:
        """Zeigt den Verlauf mit einem Agenten.

        :param fehler: Warum die Abfrage scheiterte. Dann bleibt stehen, was vom
            selben Partner schon zu sehen ist - ein leerer Verlauf saehe aus wie
            "noch keine Auftraege".
        """
        neuer_partner = self._partner_setzen(partner)
        if fehler:
            if neuer_partner or not self._blasen:
                self._hinweis_zeigen(t("chat.load_failed", fehler=fehler))
            return
        self._auftraege = list(auftraege)
        self._neu_zeichnen(ans_ende=neuer_partner)

    def gespraech_zeigen(self, partner: str, gespraech: Gespraech) -> None:
        """Zeigt, was in der Sitzung steht. Eine andere Sitzung beginnt am Ende."""
        neu = self._partner_setzen(partner) or gespraech.session_id != self._sitzung
        if neu:
            self._verborgen_bis = -1
        self._sitzung = gespraech.session_id
        # Der erste Abschnitt gehoert ans Ende geblaettert, auch wenn vorher
        # schon ein Auftrag aus dem Bus dastand.
        erstmals = gespraech.geladen and not self._gespraech.geladen
        self._gespraech = dataclasses.replace(gespraech, eintraege=list(gespraech.eintraege))
        self._neu_zeichnen(ans_ende=neu or erstmals)

    def _partner_setzen(self, partner: str) -> bool:
        """Merkt sich den Partner.

        Ein Wechsel hebt das Ausblenden auf - es gilt fuer den Verlauf, den der
        Anwender vor sich hatte, nicht fuer jeden anderen.
        """
        if partner == self._partner:
            return False
        self._partner = partner
        self._auftraege = []
        self._gespraech = Gespraech()
        self._sitzung = ""
        self._ausgeblendet.clear()
        self._verborgen_bis = -1
        return True

    @property
    def am_ende(self) -> bool:
        """Ob gerade das Neueste zu sehen ist."""
        return self._folgt or self.scroll_y >= self.max_scroll_y - 1

    def ansicht_leeren(self) -> None:
        """Blendet aus, was gerade zu sehen ist. Neues kommt wieder."""
        self._ausgeblendet.update(a.auftrag_id for a in self._auftraege)
        if self._gespraech.eintraege:
            self._verborgen_bis = self._gespraech.eintraege[-1].ort
        self._neu_zeichnen()

    def alles_zeigen(self) -> None:
        """Nimmt das Ausblenden zurueck."""
        self._ausgeblendet.clear()
        self._verborgen_bis = -1
        self._neu_zeichnen()

    @property
    def etwas_ausgeblendet(self) -> bool:
        """Ob gerade etwas verborgen ist - steuert den Menueeintrag."""
        return bool(self._ausgeblendet) or self._verborgen_bis >= 0

    def vorschlagsname(self) -> str:
        """Dateiname fuer den Speichern-Dialog, aus dem Namen des Partners."""
        rein = "".join(z for z in self._partner if z.isalnum() or z in "-_@")
        return f"verlauf-{rein or 'agent'}.txt"

    def sichtbarer_text(self) -> str:
        """Der sichtbare Verlauf als Klartext, fuer Zwischenablage und Datei."""
        return "\n\n".join(b.klartext for b in self._blasen)

    def _sichtbare_auftraege(self) -> list[Auftrag]:
        return [a for a in self._auftraege if a.auftrag_id not in self._ausgeblendet]

    def _neu_zeichnen(self, ans_ende: bool = False) -> None:
        """Bringt die Blasen auf den Stand von Gespraech und Auftraegen.

        Bestehende Blasen bleiben stehen und bekommen nur neuen Inhalt. Ein
        Neuaufbau risse den Lesenden bei jedem Takt ans Ende - bei einem offenen
        Auftrag zweimal je Sekunde.

        :param ans_ende: Auch dann ans Ende blaettern, wenn weiter oben gelesen wird.
        """
        soll = self._stuecke()
        if not soll:
            self._hinweis_zeigen(self._leerhinweis())
            return

        am_ende = ans_ende or not self._blasen or self.am_ende
        if not self._blasen:
            for kind in list(self.children):
                kind.remove()

        plaetze = {stueck.schluessel: i for i, stueck in enumerate(soll)}
        bleibt: list[Blase] = []
        zuletzt = -1
        for blase in self._blasen:
            platz = plaetze.get(blase.schluessel, -1)
            # Blasen lassen sich nicht umsortieren: was nicht mehr der Reihe nach
            # kommt, entsteht neu.
            if platz <= zuletzt or not blase.has_class(soll[platz].klasse):
                blase.remove()
                continue
            zuletzt = platz
            bleibt.append(blase)

        vorhanden = {blase.schluessel: blase for blase in bleibt}
        vor_erster = bool(bleibt) and plaetze[bleibt[0].schluessel] > 0
        geaendert = False
        neue: list[Blase] = []
        self._blasen = []
        for stueck in soll:
            alte = vorhanden.get(stueck.schluessel)
            if alte is None:
                neue.append(Blase(stueck))
                self._blasen.append(neue[-1])
                continue
            geaendert = alte.setze(stueck) or geaendert
            if neue:
                self.mount_all(neue, before=alte)
                geaendert, neue = True, []
            self._blasen.append(alte)
        if neue:
            self.mount_all(neue)
            geaendert = True
        self._fruehere_setzen()

        if am_ende and (geaendert or ans_ende):
            self._folgt = True
            self.call_after_refresh(self._folgen)
        elif vor_erster:
            # Oben kam etwas dazu. Um so viel, wie die bisher erste Blase dadurch
            # nach unten rutscht, wandert die Ansicht mit.
            self._halt = (bleibt[0], bleibt[0].virtual_region.bottom)
            self.call_after_refresh(self._zeile_halten)

    def _folgen(self) -> None:
        # Erst hier entscheiden: scroll_end() verschiebt sich selbst auf nach dem
        # Zeichnen und risse zurueck, wer inzwischen hochgeblaettert hat.
        if self._folgt:
            self.scroll_to(y=self.max_scroll_y, animate=False, immediate=True)

    def _zeile_halten(self) -> None:
        if self._halt is None:
            return
        blase, vorher = self._halt
        if self._folgt or not blase.is_attached:
            self._halt = None
            return
        # Die Unterkante: die Blase selbst verliert ihre Kopfzeile, wenn davor eine
        # Antwort desselben Agenten auftaucht.
        jetzt = blase.virtual_region.bottom
        if jetzt != vorher:
            self._halt = (blase, jetzt)
            self.scroll_to(y=self.scroll_y + jetzt - vorher, animate=False, immediate=True)
        davor = self._blasen[:self._blasen.index(blase)] if blase in self._blasen else []
        # Bis alles darueber Platz hat, meldet sich jede Groessenaenderung wieder.
        # Auch Entferntes nimmt bis dahin noch Platz weg.
        fertig = len(self.query(Blase)) == len(self._blasen)
        if fertig and all(b.region.height for b in davor):
            self._halt = None

    def watch_virtual_size(self, _alt: Size, _neu: Size) -> None:
        if self._halt is not None:
            self.call_after_refresh(self._zeile_halten)

    def _leerhinweis(self) -> str:
        if self.etwas_ausgeblendet:
            return t("chat.cleared")
        if self._gespraech.fehler:
            return t("chat.load_failed", fehler=self._gespraech.fehler)
        if self._gespraech.session_id and not self._gespraech.geladen:
            return t("chat.loading")
        return t("chat.empty")

    def _fruehere_setzen(self) -> None:
        soll = self._gespraech.fruehere and self._verborgen_bis < 0
        zeilen = list(self.query(Fruehere))
        if soll and not zeilen:
            self.mount(Fruehere(t("chat.earlier"), markup=False), before=0)
        elif not soll:
            for zeile in zeilen:
                zeile.remove()

    def on_resize(self) -> None:
        # Der Recap darueber waechst erst, wenn der Verlauf schon steht. Ohne das
        # laege die letzte Zeile dann unter dem Rand.
        if self._folgt and self._blasen:
            self.call_after_refresh(self._folgen)

    def watch_scroll_y(self, alt: float, neu: float) -> None:
        super().watch_scroll_y(alt, neu)
        if neu >= self.max_scroll_y - 1:
            self._folgt = True
        elif neu < alt:
            self._folgt = False
        if neu < alt and neu <= 1 and self._gespraech.fruehere and self._blasen:
            self.post_message(self.FruehereGewuenscht())

    # -- Stuecke ----------------------------------------------------------

    def _stuecke(self) -> list[Stueck]:
        """Gespraech und Auftraege in einer Zeitachse."""
        auftraege = self._sichtbare_auftraege()
        aus_bus = [
            (self._auftragsstueck(auftrag, nummer, ereignis), auftrag)
            for auftrag in auftraege for nummer, ereignis in enumerate(auftrag.verlauf)
        ]
        gespraech = self._gespraechsstuecke()
        if not gespraech:
            return [stueck for stueck, _auftrag in aus_bus]

        beginn = _zeitpunkt(gespraech[0].zeit)
        einzureihen: list[tuple[datetime | None, Stueck]] = []
        for stueck, auftrag in aus_bus:
            zeit = _zeitpunkt(stueck.zeit)
            aelter = zeit is not None and beginn is not None and zeit < beginn
            # Aelteres steht neben Eintraegen, die noch nicht geladen sind. Ein
            # offener Auftrag bleibt trotzdem zu sehen.
            if aelter and self._gespraech.fruehere and auftrag.zustand not in OFFENE_ZUSTAENDE:
                continue
            einzureihen.append((zeit, stueck))
        # Ohne Zeitpunkt ans Ende: dort faellt es auf, in der Mitte nicht.
        einzureihen.sort(key=lambda e: (e[0] is None, e[0].timestamp() if e[0] else 0.0))

        aus: list[Stueck] = []
        for stueck in gespraech:
            zeit = _zeitpunkt(stueck.zeit)
            while einzureihen and zeit is not None:
                frueher = einzureihen[0][0]
                if frueher is None or frueher > zeit:
                    break
                aus.append(einzureihen.pop(0)[1])
            aus.append(stueck)
        return [*aus, *(stueck for _zeit, stueck in einzureihen)]

    def _auftragsstueck(self, auftrag: Auftrag, nummer: int, ereignis: Any) -> Stueck:
        text = self._blase(ereignis, auftrag)
        return Stueck(
            schluessel=f"{auftrag.auftrag_id}/{nummer}",
            klasse="eigen" if ereignis.eigen else "fremd",
            zeit=ereignis.ts,
            klartext=text.plain,
            stand=(text.plain, tuple(text.spans)),
            bau=lambda: text,
            auftrag_id=auftrag.auftrag_id,
        )

    def _gespraechsstuecke(self) -> list[Stueck]:
        """Die Eintraege der Sitzung. Aufeinanderfolgende Werkzeugaufrufe sind EIN Stueck."""
        kennungen = [a.auftrag_id for a in self._auftraege if a.auftrag_id]
        aus: list[Stueck] = []
        werkzeuge: list[Eintrag] = []
        kopf_faellig = True
        for eintrag in self._gespraech.eintraege:
            if eintrag.ort <= self._verborgen_bis:
                continue
            if eintrag.art in ("werkzeug", "fehler"):
                werkzeuge.append(eintrag)
                continue
            if eintrag.art in ("nutzer", "post") and any(k in eintrag.text for k in kennungen):
                continue  # Steht schon als Auftrag da, dort samt Quittung.
            if werkzeuge:
                aus.append(_werkzeugstueck(werkzeuge))
                werkzeuge = []
            if eintrag.art == "agent":
                aus.append(_antwortstueck(eintrag, self._partner if kopf_faellig else ""))
                kopf_faellig = False
            else:
                aus.append(_textstueck(eintrag))
                kopf_faellig = kopf_faellig or eintrag.art in ("nutzer", "post", "schnitt")
        if werkzeuge:
            aus.append(_werkzeugstueck(werkzeuge))
        return aus

    def on_click(self, event: Click) -> None:
        """Rechtsklick meldet sich bei der App, alles andere laeuft weiter."""
        if event.button != 3:
            if isinstance(event.widget, Fruehere):
                self.post_message(self.FruehereGewuenscht())
            return
        event.stop()
        ziel = event.widget
        blase = ziel if isinstance(ziel, Blase) else None
        self.post_message(self.MenueGewuenscht((event.screen_x, event.screen_y), blase))

    def _warten_anhaengen(self, kopf: Text, auftrag: Auftrag) -> None:
        """Haengt laufende Punkte und die verstrichene Zeit an die Zustandszeile.

        Gemessen wird ab der letzten Aenderung, nicht ab dem Absenden: nimmt die
        Empfaengerin einen Auftrag nach zwei Minuten mit ``202`` an, faengt die
        Uhr fuer "arbeitet daran" wieder bei null an. Sonst stuende dort eine
        Zahl, die von der Wartezeit davor handelt.
        """
        seit = _sekunden_seit(auftrag.geaendert or auftrag.erstellt)
        if seit is None:
            return
        anzeige = warteanzeige(auftrag.zustand, seit, self._takt)
        if anzeige is None:
            return
        if anzeige.verstummt:
            kopf.append(
                f"  {t('chat.no_reply', dauer=dauer_kurz(anzeige.sekunden))}",
                style=ZUSTAND_FARBE.get("failed", "dim"),
            )
            return
        # Die Punkte in fester Breite, damit die Zeit dahinter nicht wandert.
        kopf.append(f" {anzeige.punkte:<3}", style="dim")
        kopf.append(dauer_kurz(anzeige.sekunden), style="dim")

    def _blase(self, ereignis: Any, auftrag: Auftrag) -> Text:
        """Setzt eine einzelne Blase aus Kopf und Inhalt zusammen."""
        text = Text()
        kopf = Text()
        # Name@RECHNER statt nur Name: im Mesh kann derselbe Name auf zwei
        # Rechnern vergeben sein, und ohne den Zusatz ist nicht erkennbar,
        # von wo die Antwort kam.
        #
        # Und BEIDE Seiten, nicht nur der Absender: sonst steht in der Zeile
        # zwar, wer geschrieben hat, aber nicht, an welchen von zwei
        # gleichnamigen Agenten - bei einer Quittung also nicht, wohin sie ging.
        kopf.append(f"{ereignis.absender}", style="bold")
        kopf.append(" -> ", style="dim")
        kopf.append(f"{ereignis.empfaenger} ", style="bold")
        kopf.append(format_time(ereignis.ts), style="dim")
        if ereignis.eigen:
            zustand = auftrag.zustand
            kopf.append("  ")
            kopf.append(
                t(f"state.{zustand}") if zustand else "",
                style=ZUSTAND_FARBE.get(zustand, "dim"),
            )
            self._warten_anhaengen(kopf, auftrag)
            if auftrag.topic:
                kopf.append(f"  [{auftrag.topic}]", style="dim")
        elif ereignis.status is not None:
            kopf.append("  ")
            schluessel = QUITTUNG_SCHLUESSEL.get(int(ereignis.status))
            beschriftung = t(schluessel) if schluessel else str(ereignis.status)
            kopf.append(
                f"{ereignis.status} {beschriftung}",
                style=ZUSTAND_FARBE.get(ereignis.zustand, "dim"),
            )
        text.append_text(kopf)

        inhalt = ereignis.text or ereignis.notiz
        if inhalt:
            text.append("\n")
            # Leerzeile zwischen den Absaetzen: ein einfacher Umbruch ginge im
            # Zeilenumbruch einer breiten Blase unter.
            absaetze = gliedern(str(inhalt))
            rumpf = Text("\n\n".join(absaetze))
            if len(absaetze) > 1:
                rumpf.highlight_regex(ETIKETT, "bold")
            text.append_text(rumpf)
        elif not ereignis.eigen:
            text.append("\n")
            text.append(t("chat.receipt"), style="dim italic")
        return text


def _kopf(name: str, zeit: str) -> Text:
    kopf = Text()
    kopf.append(name, style="bold")
    kopf.append(f"  {format_time(zeit)}" if zeit else "", style="dim")
    return kopf


def _schluessel(eintrag: Eintrag) -> str:
    return f"{eintrag.ort}:{eintrag.teil}"


def _antwortstueck(eintrag: Eintrag, name: str) -> Stueck:
    def bau() -> RenderableType:
        # hyperlinks=False: die Adresse steht dann sichtbar daneben. Fremdtext soll
        # keinen Link tragen, der anders aussieht als sein Ziel.
        rumpf = Markdown(eintrag.text, hyperlinks=False, code_theme="ansi_dark")
        return Group(_kopf(name, eintrag.zeit), rumpf) if name else rumpf

    kopf = f"{_kopf(name, eintrag.zeit).plain}\n" if name else ""
    return Stueck(
        schluessel=_schluessel(eintrag),
        klasse="antwort",
        zeit=eintrag.zeit,
        klartext=f"{kopf}{eintrag.text}",
        stand=name,
        bau=bau,
    )


def _werkzeugstueck(eintraege: list[Eintrag]) -> Stueck:
    text = Text()
    for eintrag in eintraege:
        if text:
            text.append("\n")
        if eintrag.art == "fehler":
            text.append(f"  {eintrag.text}", style=ZUSTAND_FARBE["failed"])
            continue
        text.append(eintrag.werkzeug, style="bold")
        text.append(f"  {eintrag.text}")
    return Stueck(
        schluessel=_schluessel(eintraege[0]),
        klasse="werkzeug",
        zeit=eintraege[0].zeit,
        klartext=text.plain,
        stand=len(eintraege),
        bau=lambda: text,
    )


def _textstueck(eintrag: Eintrag) -> Stueck:
    klasse = "hinweis"
    if eintrag.art == "nutzer":
        klasse, text = "eigen", _kopf(t("chat.input"), eintrag.zeit)
        text.append(f"\n{eintrag.text}")
    elif eintrag.art == "post":
        klasse, text = "fremd", _kopf(eintrag.von or t("chat.other_session"), eintrag.zeit)
        text.append(f"\n{eintrag.text}")
    elif eintrag.art == "schnitt":
        text = Text(t("chat.compacted"))
    elif eintrag.art == "rueckblick":
        text = Text(t("chat.recap_line", text=eintrag.text))
    else:
        text = Text(eintrag.text)
    return Stueck(
        schluessel=_schluessel(eintrag),
        klasse=klasse,
        zeit=eintrag.zeit,
        klartext=text.plain,
        stand=text.plain,
        bau=lambda: text,
    )


def _zeitpunkt(roh: str) -> datetime | None:
    """Ein ISO-Zeitpunkt mit Zeitzone, None wenn er unlesbar ist."""
    try:
        return datetime.fromisoformat(roh.replace("Z", "+00:00")).astimezone()
    except (ValueError, TypeError, OSError):
        return None


def _sekunden_seit(zeitpunkt: str) -> float | None:
    """Wie lange ein ISO-Zeitpunkt her ist. None, wenn er unlesbar ist.

    Kein Raten bei kaputten Stempeln: lieber gar keine Wartezeile als eine
    erfundene Zahl.
    """
    wert = _zeitpunkt(zeitpunkt)
    return None if wert is None else (datetime.now().astimezone() - wert).total_seconds()
