"""Woran in der Zusammenarbeit der Sitzungen gerade etwas zu verbessern ist.

Feste Regeln ueber den Bestand, den die Oberflaeche ohnehin alle paar Sekunden
holt. Kein Modellaufruf, keine eigene Abfrage. Je Regel gibt es hoechstens einen
Hinweis: sieben untaetige Sitzungen sind EIN Problem, nicht sieben.

Hier stehen nur die Fakten. Den Satz dazu baut die Oberflaeche.
"""

from __future__ import annotations

import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from chatterdome.kern.modelle import Agent, Bestand, gemeinsame_ordner, kennung
from chatterdome.kern.sicherung import Ungesichert

LIMIT = "limit"
WARTET = "wartet"
ORDNER = "ordner"
VERWAIST = "verwaist"
KONTEXT = "kontext"
WISSEN = "wissen"

REGELN = (LIMIT, WARTET, ORDNER, VERWAIST, KONTEXT, WISSEN)
"""In der Reihenfolge der Dringlichkeit."""

HOECHSTENS = 3
"""So viele Hinweise stehen zugleich da."""

LIMIT_5H_PROZENT = 80.0
LIMIT_7T_PROZENT = 90.0

WARTET_MINUTEN = 10
"""Kuerzer zu warten ist normal, die Zeile selbst ist dann schon markiert."""

KONTEXT_GROSS = 300_000
"""Ab hier lohnt es, vor einem neuen Thema aufzuraeumen.

Bewusst unter ``KONTEXT_ENG``: dort geht es darum, dass der Platz knapp wird,
hier darum, dass jede weitere Anfrage alles Bisherige mitliest."""

FENSTER_5H = "5h"
FENSTER_7T = "7d"


@dataclass(frozen=True, slots=True)
class Hinweis:
    """Ein Befund mit den Zahlen, auf denen er beruht."""

    regel: str
    agenten: list[Agent] = field(default_factory=list)
    """Wen es betrifft, der wichtigste zuerst. Beim Limit leer."""

    fenster: str = ""
    prozent: float = 0.0
    bis: int = 0
    """Ende des Fensters in Unix-Sekunden, 0 wenn unbekannt."""

    arbeitend: int = 0
    """Wie viele Sitzungen gerade am Limit zehren."""

    ordner: list[Ungesichert] = field(default_factory=list)
    """Gedaechtnisordner, die es nur auf diesem Rechner gibt."""

    @property
    def schluessel(self) -> set[tuple[str, str]]:
        """Was beim Ausblenden zu merken ist: Regel und Sitzung oder Fenster."""
        if self.regel == LIMIT:
            return {(self.regel, f"{self.fenster}/{self.bis}")}
        if self.regel == WISSEN:
            return {(self.regel, str(u.pfad)) for u in self.ordner}
        return {(self.regel, _sitzung(a)) for a in self.agenten}


def _sitzung(a: Agent) -> str:
    return f"{kennung(a)}/{a.session_id}"


def _still_seit(a: Agent, dauer: timedelta, jetzt: datetime) -> bool:
    try:
        zuletzt = datetime.fromisoformat(a.letzte_zeit.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return False
    return jetzt - zuletzt >= dauer


def _limit(bestand: Bestand, jetzt: float) -> list[Hinweis]:
    """Das Fenster, das eher eng wird. Ein abgelaufenes sagt nichts mehr."""
    werte = bestand.limits
    if werte is None:
        return []
    arbeitend = sum(1 for a in bestand.agenten if a.erreichbar and a.status == "busy")
    treffer = [
        Hinweis(LIMIT, fenster=fenster, prozent=prozent, bis=bis, arbeitend=arbeitend)
        for fenster, prozent, bis, grenze in (
            (FENSTER_5H, werte.fuenf_stunden, werte.fuenf_stunden_bis, LIMIT_5H_PROZENT),
            (FENSTER_7T, werte.sieben_tage, werte.sieben_tage_bis, LIMIT_7T_PROZENT),
        )
        if prozent is not None and prozent >= grenze and (not bis or bis > jetzt)
    ]
    return sorted(treffer, key=lambda h: -h.prozent)


def _gemeinsam_beschaeftigt(agenten: list[Agent]) -> list[Hinweis]:
    """Je Ordner, in dem mindestens zwei Sitzungen zugleich arbeiten."""
    arbeitend = {kennung(a): a for a in agenten if a.status == "busy"}
    gruppen: dict[frozenset[str], list[Agent]] = {}
    nachbarn = gemeinsame_ordner(arbeitend.values())
    for k in nachbarn:
        a = arbeitend[k]
        rechner = a.rechner.upper()
        mit = [b for b in arbeitend.values()
               if b.rechner.upper() == rechner and (b is a or b.name in nachbarn[k])]
        gruppen[frozenset(map(kennung, mit))] = mit
    return [Hinweis(ORDNER, mit) for mit in sorted(gruppen.values(), key=len, reverse=True)]


def finde_hinweise(
    bestand: Bestand,
    *,
    ungesichert: Sequence[Ungesichert] = (),
    aus: Collection[str] = (),
    verborgen: Collection[tuple[str, str]] = (),
    jetzt: datetime | None = None,
) -> list[Hinweis]:
    """Wertet alle Regeln aus.

    :param ungesichert: Ergebnis von ``sicherung.nur_lokal``, das laeuft seltener.
    :param aus: Dauerhaft abgeschaltete Regeln.
    :param verborgen: Ausgeblendete Befunde, siehe ``Hinweis.schluessel``. Kommt eine
        weitere Sitzung dazu, erscheint der Hinweis wieder, aber nur mit ihr.
    :returns: Hoechstens einen Hinweis je Regel, der dringendste zuerst.
    """
    uhr = jetzt.astimezone() if jetzt is not None else datetime.now().astimezone()
    sekunden = jetzt.timestamp() if jetzt is not None else time.time()
    # Wer nicht erreichbar ist, traegt einen alten Stand. Daraus folgt nichts.
    da = [a for a in bestand.agenten if a.erreichbar]
    frei = sorted((a for a in da if a.status == "idle"), key=lambda a: -a.kontext)

    def offen(regel: str, agenten: list[Agent]) -> list[Hinweis]:
        rest = [a for a in agenten if (regel, _sitzung(a)) not in verborgen]
        return [Hinweis(regel, rest)] if rest else []

    frist = timedelta(minutes=WARTET_MINUTEN)
    verwaist = [a for a in frei if a.verwaist(uhr)]
    offene_ordner = [u for u in ungesichert if (WISSEN, str(u.pfad)) not in verborgen]
    befunde = {
        LIMIT: [h for h in _limit(bestand, sekunden) if not h.schluessel & set(verborgen)],
        WARTET: offen(WARTET, sorted(
            (a for a in da if a.wartet and _still_seit(a, frist, uhr)),
            key=lambda a: a.letzte_zeit)),
        # Ein ausgeblendeter Ordner bleibt es, solange niemand dazukommt.
        ORDNER: [h for h in _gemeinsam_beschaeftigt(da) if h.schluessel - set(verborgen)],
        VERWAIST: offen(VERWAIST, verwaist),
        KONTEXT: offen(KONTEXT, [
            a for a in frei if a.kontext >= KONTEXT_GROSS and a not in verwaist]),
        WISSEN: [Hinweis(WISSEN, ordner=offene_ordner)] if offene_ordner else [],
    }
    return [befunde[regel][0] for regel in REGELN if regel not in aus and befunde[regel]]
