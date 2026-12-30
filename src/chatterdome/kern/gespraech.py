"""Das Gespraech einer Sitzung und sein Recap.

Gelesen wird es stueckweise von ``skills/operator/gespraech.mjs``. Hier stehen nur
die Daten, das Aneinandersetzen der Abschnitte und die Zusammenfassung daraus.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

HOECHSTENS = 600
"""So viele Eintraege bleiben beim Mitlesen stehen. Eine Sitzung laeuft tagelang."""

NACH_KUERZUNG = 450

RECAP_LAENGE = 400

DATEIEN_IM_RECAP = 5


@dataclass(frozen=True)
class Eintrag:
    """Ein sichtbares Stueck des Gespraechs."""

    ort: int
    """Byte-Versatz der Transkriptzeile. Zusammen mit ``teil`` eindeutig und bleibend."""

    teil: int
    zeit: str
    art: str
    """nutzer, agent, werkzeug, fehler, post, hinweis, rueckblick oder schnitt."""

    text: str = ""
    werkzeug: str = ""
    datei: str = ""
    von: str = ""


@dataclass
class Abschnitt:
    """Eine Antwort des Lesers: Eintraege zwischen zwei Byte-Marken."""

    eintraege: list[Eintrag] = field(default_factory=list)
    anfang: int = 0
    ende: int = 0
    neu: bool = False
    """Schliesst nicht an die verlangte Marke an und ersetzt das Bisherige."""

    fehler: str = ""


@dataclass
class Gespraech:
    """Was von einer Sitzung gerade geladen ist."""

    session_id: str = ""
    rechner: str = ""
    eintraege: list[Eintrag] = field(default_factory=list)
    anfang: int = 0
    ende: int | None = None
    """None, solange noch kein Abschnitt da ist."""

    fehler: str = ""

    @property
    def geladen(self) -> bool:
        return self.ende is not None

    @property
    def fruehere(self) -> bool:
        """Ob vor dem ersten Eintrag noch etwas im Transkript steht."""
        return self.geladen and self.anfang > 0

    def uebernehmen(self, abschnitt: Abschnitt) -> bool:
        """Haengt Neues an.

        :returns: Ob sich etwas geaendert hat.
        """
        if abschnitt.fehler:
            geaendert = self.fehler != abschnitt.fehler
            self.fehler = abschnitt.fehler
            return geaendert
        hatte_fehler, self.fehler = bool(self.fehler), ""
        if abschnitt.neu or self.ende is None:
            self.eintraege = list(abschnitt.eintraege)
            self.anfang, self.ende = abschnitt.anfang, abschnitt.ende
            return True
        if abschnitt.anfang != self.ende:
            return hatte_fehler  # Antwort auf eine ueberholte Frage.
        self.ende = abschnitt.ende
        self.eintraege += abschnitt.eintraege
        return bool(abschnitt.eintraege) or hatte_fehler

    def voranstellen(self, abschnitt: Abschnitt) -> bool:
        """Setzt einen frueheren Abschnitt davor, wenn er lueckenlos anschliesst."""
        if abschnitt.fehler or not self.geladen or abschnitt.ende != self.anfang:
            return False
        self.eintraege = [*abschnitt.eintraege, *self.eintraege]
        self.anfang = abschnitt.anfang
        return True

    def kuerzen(self) -> None:
        """Laesst die aeltesten Eintraege los. Sie lassen sich jederzeit nachladen."""
        if len(self.eintraege) <= HOECHSTENS:
            return
        ab = len(self.eintraege) - NACH_KUERZUNG
        # Nur an einer Zeilengrenze: die Marke ist der Anfang einer ganzen Zeile.
        while ab > 0 and self.eintraege[ab].ort == self.eintraege[ab - 1].ort:
            ab -= 1
        self.eintraege = self.eintraege[ab:]
        self.anfang = self.eintraege[0].ort


@dataclass(frozen=True)
class Recap:
    """Woran die Sitzung sitzt und wo sie steht. Leere Felder heissen: nichts bekannt."""

    auftrag: str = ""
    stand: str = ""
    stand_zeit: str = ""
    frage: str = ""
    dateien: tuple[str, ...] = ()
    weitere_dateien: int = 0

    def __bool__(self) -> bool:
        return bool(self.auftrag or self.stand)


_NEBENSACHE = {"hinweis", "rueckblick", "schnitt"}


def schlicht(text: str) -> str:
    """Nimmt einem Markdown-Text die Auszeichnung und die Umbrueche."""
    text = re.sub(r"```.*?(```|\Z)", " ", text, flags=re.DOTALL)
    text = re.sub(r"\[([^\[\]]+)\]\([^)]{0,2000}\)", r"\1", text)
    text = re.sub(r"^\s*(#{1,6}|[-*+]|\d+\.|>)\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\*\*|__|`", "", text)
    return " ".join(text.split())


def _gekuerzt(text: str, grenze: int = RECAP_LAENGE) -> str:
    return text if len(text) <= grenze else f"{text[: grenze - 3].rstrip()}..."


def _offene_frage(text: str) -> str:
    """Die letzte Frage, wenn die Antwort mit einer endet - sonst nichts."""
    absaetze = [a for a in re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)", text) if a.strip()]
    for absatz in reversed(absaetze[-2:]):
        saetze = re.split(r"(?<=[.!?])\s+", schlicht(absatz))
        fragen = [s for s in saetze if s.endswith("?")]
        if fragen:
            return _gekuerzt(fragen[-1])
    return ""


def recap(eintraege: Iterable[Eintrag]) -> Recap:
    """Fasst zusammen, ohne ein Modell zu fragen.

    Der Stand ist der Rueckblick, den Claude Code selbst ins Transkript schreibt,
    sofern seitdem nichts Neues verlangt wurde. Sonst der Anfang der letzten Antwort.
    """
    liste = list(eintraege)
    letzter = max((i for i, e in enumerate(liste) if e.art == "nutzer"), default=-1)
    auftrag = _gekuerzt(schlicht(liste[letzter].text)) if letzter >= 0 else ""
    danach = liste[letzter + 1 :]

    antwort = next((e for e in reversed(danach) if e.art == "agent"), None)
    rueckblick = next((e for e in reversed(danach) if e.art == "rueckblick"), None)
    if rueckblick is not None and antwort is not None and antwort.ort > rueckblick.ort:
        rueckblick = None  # Seitdem ging es ohne neuen Auftrag weiter.

    stand = stand_zeit = frage = ""
    if rueckblick is not None:
        stand, stand_zeit = _gekuerzt(schlicht(rueckblick.text)), rueckblick.zeit
    elif antwort is not None:
        absaetze = (schlicht(a) for a in re.split(r"\n\s*\n", antwort.text))
        stand = _gekuerzt(next((a for a in absaetze if a), ""))
        stand_zeit = antwort.zeit
    wesentlich = [e for e in danach if e.art not in _NEBENSACHE]
    # Kommt nach der Frage noch Arbeit, hat sich die Sitzung selbst geantwortet.
    if antwort is not None and wesentlich[-1] is antwort:
        frage = _offene_frage(antwort.text)
        if frage and frage in stand:
            frage = ""

    dateien = list(dict.fromkeys(
        re.split(r"[\\/]", e.datei)[-1] for e in danach if e.datei
    ))
    return Recap(
        auftrag=auftrag,
        stand=stand,
        stand_zeit=stand_zeit,
        frage=frage,
        dateien=tuple(dateien[-DATEIEN_IM_RECAP:]),
        weitere_dateien=max(0, len(dateien) - DATEIEN_IM_RECAP),
    )
