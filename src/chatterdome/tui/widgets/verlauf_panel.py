"""Auftragsverlauf mit einem Agenten, im Muster eines Nachrichtenverlaufs.

Es ist bewusst kein Chat: eine laufende interaktive Sitzung hat keinen
Eingang, ein neuer Zug entsteht nur durch eine Eingabe des Benutzers. Was hier
steht, sind abgelegte Auftraege und die Quittungen des Empfaengers - deshalb
tragen die Blasen einen Zustand und keine Haken.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.events import Click
from textual.message import Message
from textual.widgets import Static

from chatterdome.i18n import format_time, t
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


class Blase(Static):
    """Eine einzelne Verlaufsblase.

    Traegt ihren Auftrag und ihren Klartext mit sich, damit das Kontextmenue
    weiss, worauf es zeigt, und damit Kopieren ohne Rich-Auszeichnung geht.
    """

    def __init__(self, inhalt: Text, auftrag_id: str, **kwargs: Any) -> None:
        super().__init__(inhalt, **kwargs)
        self.auftrag_id = auftrag_id
        self.klartext = inhalt.plain
        self._inhalt = inhalt

    def setze(self, inhalt: Text) -> bool:
        """Uebernimmt einen neuen Inhalt.

        :returns: Ob sich etwas geaendert hat.
        """
        if inhalt == self._inhalt and inhalt.spans == self._inhalt.spans:
            return False
        self._inhalt = inhalt
        self.klartext = inhalt.plain
        self.update(inhalt)
        return True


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

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._partner = ""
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
        if fehler:
            if partner != self._partner or not self._blasen:
                self._partner = partner
                self._auftraege = []
                self._hinweis_zeigen(t("chat.load_failed", fehler=fehler))
            return
        neuer_partner = partner != self._partner
        # Ein Wechsel des Partners hebt das Ausblenden auf - die Marke gilt fuer
        # den Verlauf, den der Anwender vor sich hatte, nicht fuer jeden anderen.
        if neuer_partner:
            self._ausgeblendet.clear()
        self._partner = partner
        self._auftraege = list(auftraege)
        self._neu_zeichnen(ans_ende=neuer_partner)

    def ansicht_leeren(self) -> None:
        """Blendet aus, was gerade zu sehen ist. Neue Auftraege kommen wieder."""
        self._ausgeblendet.update(a.auftrag_id for a in self._auftraege)
        self._neu_zeichnen()

    def alles_zeigen(self) -> None:
        """Nimmt das Ausblenden zurueck."""
        self._ausgeblendet.clear()
        self._neu_zeichnen()

    @property
    def etwas_ausgeblendet(self) -> bool:
        """Ob gerade etwas verborgen ist - steuert den Menueeintrag."""
        return bool(self._ausgeblendet)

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
        """Bringt die Blasen auf den Stand der Auftraege.

        Bestehende Blasen bleiben stehen und bekommen nur neuen Inhalt. Ein
        Neuaufbau risse den Lesenden bei jedem Takt ans Ende - bei einem offenen
        Auftrag zweimal je Sekunde.

        :param ans_ende: Auch dann ans Ende blaettern, wenn weiter oben gelesen wird.
        """
        sichtbar = self._sichtbare_auftraege()
        if not sichtbar:
            self._hinweis_zeigen(t("chat.cleared") if self._ausgeblendet else t("chat.empty"))
            return

        am_ende = ans_ende or not self._blasen or self.scroll_y >= self.max_scroll_y - 1
        if not self._blasen:
            for kind in list(self.children):
                kind.remove()

        soll = [
            (auftrag.auftrag_id, "eigen" if ereignis.eigen else "fremd",
             self._blase(ereignis, auftrag))
            for auftrag in sichtbar for ereignis in auftrag.verlauf
        ]
        gleich = 0
        for blase, (auftrag_id, seite, _inhalt) in zip(self._blasen, soll, strict=False):
            if blase.auftrag_id != auftrag_id or not blase.has_class(seite):
                break
            gleich += 1

        geaendert = False
        for blase, (_id, _seite, inhalt) in zip(self._blasen[:gleich], soll, strict=False):
            geaendert = blase.setze(inhalt) or geaendert
        for blase in self._blasen[gleich:]:
            blase.remove()
        neu = [
            Blase(inhalt, auftrag_id, classes=f"blase {seite}")
            for auftrag_id, seite, inhalt in soll[gleich:]
        ]
        self._blasen = [*self._blasen[:gleich], *neu]
        if neu:
            self.mount_all(neu)
        if am_ende and (neu or geaendert or ans_ende):
            self.scroll_end(animate=False)

    def on_click(self, event: Click) -> None:
        """Rechtsklick meldet sich bei der App, alles andere laeuft weiter."""
        if event.button != 3:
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


def _sekunden_seit(zeitpunkt: str) -> float | None:
    """Wie lange ein ISO-Zeitpunkt her ist. None, wenn er unlesbar ist.

    Kein Raten bei kaputten Stempeln: lieber gar keine Wartezeile als eine
    erfundene Zahl.
    """
    if not zeitpunkt:
        return None
    try:
        wert = datetime.fromisoformat(zeitpunkt.replace("Z", "+00:00")).astimezone()
    except (ValueError, TypeError):
        return None
    return (datetime.now().astimezone() - wert).total_seconds()
