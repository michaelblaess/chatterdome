"""Datenmodelle des Kerns - UI-frei, von TUI und Web gleichermassen benutzt."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum

# Kontext-Schwellen. Bewusst ABSOLUT und nicht in Prozent: das Kontextfenster
# ist nicht zuverlaessig bekannt. Der Operator erkennt das 1M-Fenster an "[1m]"
# in der Modell-ID, doch das Transkript liefert dieselbe Sitzung auch als
# schlichtes "claude-opus-5" (geprueft 01.08.2026, eigene Sitzung mit 412k
# Kontext und ID ohne Marker). Ein Prozentwert waere damit geraten.
KONTEXT_ENG = 600_000
KONTEXT_KRITISCH = 800_000

VERWAIST_STUNDEN = 24
"""Ab wann eine laufende Sitzung als verwaist gilt.

Dieselbe Frist wie der Verfall eines unangenommenen Auftrags im Bus. Das ist
kein Zufall, sondern dieselbe Aussage aus zwei Richtungen: was einen Tag lang
niemand angefasst hat, wartet nicht mehr, sondern liegt.
"""


def startzeit(bezug: str, laufzeit_ms: int) -> str:
    """Wann ein Prozess gestartet wurde, als ISO-Zeitstempel.

    :param bezug: Zeitpunkt der Abfrage, auf den sich die Laufzeit bezieht.
    :param laufzeit_ms: Laufzeit des Prozesses bis zu diesem Zeitpunkt.
    :returns: leer, wenn sich nichts sagen laesst - nichts wird geraten.
    """
    if laufzeit_ms <= 0 or not bezug:
        return ""
    try:
        jetzt = datetime.fromisoformat(bezug.replace("Z", "+00:00"))
    except ValueError:
        return ""
    # Ohne Zeitzone liest Node den Wert als Ortszeit, Python als naiv - der
    # Vergleich im Bus waere um Stunden verschoben.
    if jetzt.tzinfo is None:
        return ""
    return (jetzt - timedelta(milliseconds=laufzeit_ms)).isoformat()


class Ampel(Enum):
    """Verfuegbarkeit eines Agenten. Eine Ampel hat drei Farben, mehr nicht."""

    FREI = "gruen"
    """Wartet auf Eingabe, kann Auftraege annehmen."""

    BESCHAEFTIGT = "gelb"
    """Arbeitet gerade."""

    WEG = "rot"
    """Nicht erreichbar oder Fehler."""


@dataclass(slots=True)
class Agent:
    """Eine laufende Claude-Code-Sitzung.

    Die Felder entsprechen der Ausgabe von ``chatterdome status --json``. Werte,
    die dort fehlen koennen, sind hier optional - nichts wird ersatzweise
    geraten.
    """

    name: str
    status: str
    rechner: str
    pid: int | None = None
    session_id: str = ""
    selbst: bool = False
    laufzeit_ms: int = 0
    gespraech_ms: int = 0
    fortgesetzt: bool = False
    post: int = 0
    kontext: int = 0
    tokens: int = 0
    cache_gelesen: int = 0
    modell: str | None = None
    version: str | None = None
    """Claude-Code-Version dieser Sitzung, aus dem Transkript."""

    system: str | None = None
    """Betriebssystem des Rechners, auf dem die Sitzung laeuft."""

    letztes_tool: str | None = None
    letzte_zeit: str = ""
    """ISO-Zeitstempel des letzten Transkript-Eintrags."""

    aufgabe: str | None = None
    cwd: str = ""
    nach_compact: bool = False
    erreichbar: bool = True
    wartet_auf: str = ""
    """Worauf die Sitzung wartet, woertlich von Claude Code (``waitingFor``).

    Etwa "permission prompt" oder "input needed". Nur bei ``status == "waiting"`` belegt.
    """

    @property
    def wartet(self) -> bool:
        """Wahr, wenn die Sitzung ohne eine Entscheidung des Anwenders nicht weiterkommt."""
        return self.erreichbar and self.status == "waiting"

    @property
    def ampel(self) -> Ampel:
        """Verfuegbarkeit als Ampelfarbe.

        Eine wartende Sitzung ist NICHT frei: sie haengt an einer Freigabe und
        nimmt keinen Auftrag an. Die Ampel behaelt trotzdem ihre drei Farben,
        das Warten zeigt die Oberflaeche ueber ``wartet`` zusaetzlich an.
        """
        if not self.erreichbar:
            return Ampel.WEG
        return Ampel.BESCHAEFTIGT if self.status in ("busy", "waiting") else Ampel.FREI

    @property
    def kontext_eng(self) -> bool:
        """Wahr, wenn ein /compact langsam faellig wird."""
        return self.kontext >= KONTEXT_ENG

    @property
    def kontext_kritisch(self) -> bool:
        """Wahr, wenn der Kontext kritisch voll ist."""
        return self.kontext >= KONTEXT_KRITISCH

    def verwaist(self, jetzt: datetime | None = None) -> bool:
        """Wahr, wenn die Sitzung zwar laeuft, aber laengst nichts mehr tut.

        Anlass ist eine Petra auf RAINBOW, die am 09.08.2026 seit 151 Stunden
        lief und zuletzt vor fuenf Tagen aktiv war - sie belegte einen Namen
        und 86k Kontext, ohne dass es jemandem auffiel.

        Bewusst KEINE Aussage darueber, ob der Prozess noch lebt: das sagt
        schon die Ampel. Hier geht es allein darum, dass seit
        ``VERWAIST_STUNDEN`` nichts mehr passiert ist.

        Fehlt der Zeitstempel oder ist er unlesbar, ist die Antwort **nein**.
        Eine frisch gestartete Sitzung hat noch keinen Transkript-Eintrag, und
        die als tot zu markieren waere schlimmer als gar keine Markierung.
        """
        if not self.erreichbar or not self.letzte_zeit:
            return False
        try:
            wert = datetime.fromisoformat(self.letzte_zeit.replace("Z", "+00:00")).astimezone()
        except (ValueError, TypeError):
            return False
        bezug = jetzt.astimezone() if jetzt is not None else datetime.now().astimezone()
        return (bezug - wert) >= timedelta(hours=VERWAIST_STUNDEN)


@dataclass(slots=True)
class Ereignis:
    """Ein einzelner Eintrag im Verlauf eines Auftrags."""

    art: str
    """``auftrag`` fuer die Anweisung, ``quittung`` fuer die Antwort."""

    ts: str
    von: str = ""
    an: str = ""
    text: str = ""
    zustand: str = ""
    status: int | None = None
    notiz: str = ""
    host: str = ""
    """Rechner des Absenders dieses Eintrags.

    Beim Auftrag ist das ``von_host`` (wo er abgeschickt wurde), bei der
    Quittung der Rechner des Agenten. Ein blosser Name genuegt im Mesh nicht:
    derselbe Name kann auf zwei Rechnern vergeben sein, und beim Lesen ist
    nicht erkennbar, wer geantwortet hat.
    """

    an_host: str = ""
    """Rechner des Empfaengers, das Gegenstueck zu ``host``.

    Aus demselben Grund noetig: ohne ihn steht in der Zeile zwar, WER etwas
    geschickt hat, aber nicht, an WELCHEN von zwei gleichnamigen Agenten.
    """

    @property
    def eigen(self) -> bool:
        """Wahr, wenn dieser Eintrag von uns stammt (rechte Blase)."""
        return self.art == "auftrag"

    @property
    def absender(self) -> str:
        """Absender als ``Name@RECHNER``, oder nur der Name ohne Rechner."""
        name = self.von or "?"
        return f"{name}@{self.host.upper()}" if self.host else name

    @property
    def empfaenger(self) -> str:
        """Empfaenger als ``Name@RECHNER``, oder nur der Name ohne Rechner."""
        name = self.an or "?"
        return f"{name}@{self.an_host.upper()}" if self.an_host else name


OFFENE_ZUSTAENDE = frozenset({"submitted", "working", "input_required"})
"""Zustaende, in denen ein Auftrag noch auf Bearbeitung wartet."""

GESCHEITERTE_ZUSTAENDE = frozenset({"failed", "cancelled", "expired"})


@dataclass(slots=True)
class Auftrag:
    """Ein Auftrag mit Zustand, wie ihn der Bus fuehrt.

    Die Zustaende folgen dem A2A-Vokabular: submitted, working,
    input_required, completed, failed, cancelled - dazu ``expired`` als
    einzige Ergaenzung, siehe speicher.mjs.
    """

    auftrag_id: str
    zustand: str
    von: str = ""
    an: str = ""
    topic: str = ""
    text: str = ""
    erstellt: str = ""
    geaendert: str = ""
    quittung_erwartet: bool = False
    verlauf: list[Ereignis] = field(default_factory=list)

    an_session: str = ""
    """Sitzung, an die der Auftrag gebunden ist. Leer bei Rollenadressierung."""

    bindung: str = ""
    """``session``, ``rolle`` oder ``offen``.

    Ein Name ist eine Pacht: er wird freigegeben und neu vergeben. Ein Auftrag
    ohne Bindung an die Sitzung erreicht deshalb auch einen spaeteren Traeger
    desselben Namens - am 07.08.2026 genau so geschehen. Leer bedeutet
    Altbestand von vor dieser Unterscheidung.
    """

    host: str = ""
    """Rechner des Empfaengers."""

    von_host: str = ""
    """Rechner des Absenders."""

    @property
    def offen(self) -> bool:
        return self.zustand in OFFENE_ZUSTAENDE

    @property
    def an_person(self) -> bool:
        """Wahr, wenn eine bestimmte Sitzung gemeint war und nicht der Name."""
        return bool(self.an_session)


@dataclass(slots=True)
class Busbestand:
    """Alles, was auf einem Rechner im Bus liegt."""

    rechner: str = ""
    zeit: str = ""
    verfall_stunden: int = 0
    auftraege: list[Auftrag] = field(default_factory=list)
    fehler: str = ""


@dataclass(slots=True)
class Namenspool:
    """Das aktive Namensmotiv und was davon noch frei ist."""

    motiv: str = ""
    namen: list[str] = field(default_factory=list)
    """Namen des Motivs, ohne die reservierten."""

    frei: list[str] = field(default_factory=list)
    reserviert: list[str] = field(default_factory=list)
    vergeben: dict[str, str] = field(default_factory=dict)
    """Sitzungs-ID auf Name."""

    fehler: str = ""
    """Warum der Pool nicht zu lesen war, leer bei Erfolg."""


@dataclass(slots=True)
class Limits:
    """Verbrauch des Abos, wie Claude Code ihn der Statuszeile meldet."""

    fuenf_stunden: float | None = None
    """Prozent des 5-Stunden-Fensters, 0 bis 100."""

    fuenf_stunden_bis: int = 0
    """Ende des Fensters in Unix-Sekunden, 0 wenn unbekannt."""

    sieben_tage: float | None = None
    sieben_tage_bis: int = 0
    stand: str = ""
    """ISO-Zeitstempel der letzten Meldung - nur so frisch wie die letzte Antwort."""


@dataclass(slots=True)
class Bestand:
    """Was eine Abfrage insgesamt geliefert hat."""

    rechner: str
    zeit: str
    agenten: list[Agent] = field(default_factory=list)
    fehler: list[str] = field(default_factory=list)
    """Hosts, die nicht geantwortet haben - je Eintrag eine Meldung."""

    system: str = ""
    """Betriebssystem dieses Rechners."""

    anmeldung: str = ""
    """ISO-Zeitstempel, bis wann die Anmeldung gilt (Refresh-Token)."""

    claude_version: str = ""
    """Installierte Claude-Code-Version dieses Rechners."""

    systeme: dict[str, str] = field(default_factory=dict)
    """Rechnername auf Betriebssystem - bei Mesh mehrere Eintraege."""

    vollstaendig: bool = True
    """Falsch, wenn die Abfrage oder die Instanzliste DIESES Rechners scheiterte.

    Dann sagt eine fehlende Sitzung NICHTS: sie kann laufen. Wer aus dem Fehlen
    etwas ableitet (beenden, neu starten, uebernehmen), muss das vorher pruefen.
    """

    ausgefallen: set[str] = field(default_factory=set)
    """Rechner (Grossbuchstaben), deren Sitzungen diesmal unbekannt sind."""

    limits: Limits | None = None

    @property
    def wartende(self) -> list[Agent]:
        return [a for a in self.agenten if a.wartet]

    @property
    def beschaeftigt(self) -> int:
        return sum(1 for a in self.agenten if a.ampel is Ampel.BESCHAEFTIGT)

    @property
    def offene_auftraege(self) -> int:
        return sum(a.post for a in self.agenten)

    @property
    def tokens(self) -> int:
        """Verbrauch - nur belegt, wenn mit --tokens abgefragt wurde."""
        return sum(a.tokens for a in self.agenten)

    @property
    def kontext(self) -> int:
        """Summe der belegten Kontexte. Steht in jeder Abfrage."""
        return sum(a.kontext for a in self.agenten)


def kennung(a: Agent) -> str:
    """Eindeutige Kennung eines Agenten im ganzen Mesh.

    Der Name allein genuegt NICHT. Er ist eine Pacht pro Rechner, dieselbe
    Pacht kann auf zwei Rechnern gleichzeitig laufen - "Petra" lief am
    09.08.2026 auf RAINBOW und SENZA. Wer einen Agenten ueber den blossen
    Namen wiederfindet, trifft den ERSTEN und damit unter Umstaenden den
    falschen.

    Genau so ist es in der Oberflaeche passiert: die Tabelle stellte den
    Cursor nach jedem Neuaufbau ueber den Namen wieder her, landete auf
    Petra@RAINBOW statt auf der gewaehlten Petra@SENZA - und der naechste
    Auftrag ging an die falsche Sitzung. Der Fehler verstaerkte sich selbst,
    weil die Liste nach offener Post sortiert ist und die falsch belieferte
    Sitzung dadurch weiter nach oben rutschte.

    Bewusst NICHT die Session-ID: die aendert sich beim Fortsetzen einer
    Sitzung, und dann verloere die Oberflaeche bei jedem Neustart ihre
    Auswahl. Rechner plus Name ist genau so stabil wie die Pacht selbst.
    """
    return f"{a.rechner.upper()}/{a.name.casefold()}"


def geteilte_namen(agenten: Iterable[Agent]) -> set[str]:
    """Namen, die auf mehr als einem Rechner leben.

    Der Name ist eine Pacht PRO Rechner - dass "Petra" gleichzeitig auf
    RAINBOW und SENZA laeuft, ist kein Fehler, die Sitzungen haben eigene IDs.
    Michaels Vorgabe vom 09.08.2026: ein mesh-weit eindeutiger Pool waere die
    falsche Medizin, weil er mit jedem weiteren Rechner schneller leer laeuft.
    Eindeutig sein muss die ADRESSE, und die Oberflaeche muss zeigen, wann der
    blosse Name dafuer nicht reicht.

    Verglichen wird ohne Ruecksicht auf Gross- und Kleinschreibung, weil die
    Namenstabelle des Bus es genauso haelt. Zurueck kommen die Namen in
    Kleinschreibung - der Aufrufer vergleicht damit, er zeigt sie nicht an.

    Zwei Sitzungen auf DEMSELBEN Rechner zaehlen NICHT: dort verhindert der
    Pool die Dopplung bereits, und ein Treffer waere ein anderer Fehler.
    """
    rechner_je_name: dict[str, set[str]] = {}
    for a in agenten:
        if not a.name:
            continue
        rechner_je_name.setdefault(a.name.lower(), set()).add(a.rechner.upper())
    return {name for name, hosts in rechner_je_name.items() if len(hosts) > 1}


def mit_letztem_stand(neu: Bestand, alt: Bestand | None) -> Bestand:
    """Ergaenzt, was eine teilweise gescheiterte Abfrage nicht liefern konnte.

    Eine gescheiterte Abfrage sagt nichts darueber, was laeuft. Ohne diesen
    Schritt verschwaenden die betroffenen Sitzungen aus der Anzeige, und mit
    ihnen die Auswahl.

    Ergaenzt werden die Rechner aus ``neu.ausgefallen`` und bei ``not
    neu.vollstaendig`` der eigene. Scheiterte die ganze Abfrage (kein Agent und
    kein benannter Rechner), sind es alle. Ferne tragen danach
    ``erreichbar=False``, eigene bleiben, wie sie zuletzt waren.

    :returns: ``neu`` selbst, wenn nichts fehlt, sonst eine Kopie. ``fehler``,
        ``ausgefallen`` und ``vollstaendig`` stammen immer aus ``neu``.
    """
    if alt is None or (neu.vollstaendig and not neu.ausgefallen):
        return neu
    eigener = (neu.rechner or alt.rechner).upper()
    alles = not neu.vollstaendig and not neu.ausgefallen and not neu.agenten
    betroffen = {r.upper() for r in neu.ausgefallen}
    if not neu.vollstaendig:
        betroffen.add(eigener)

    vorhanden = {(kennung(a), a.session_id) for a in neu.agenten}
    ergaenzt: list[Agent] = []
    for a in alt.agenten:
        rechner = a.rechner.upper()
        if (kennung(a), a.session_id) in vorhanden or not (alles or rechner in betroffen):
            continue
        ergaenzt.append(a if rechner == eigener else replace(a, erreichbar=False))
    return replace(
        neu,
        agenten=[*neu.agenten, *ergaenzt],
        zeit=neu.zeit or alt.zeit,
        system=neu.system or alt.system,
        anmeldung=neu.anmeldung or alt.anmeldung,
        claude_version=neu.claude_version or alt.claude_version,
        systeme={**alt.systeme, **neu.systeme},
        limits=neu.limits if neu.limits is not None else alt.limits,
    )


def _ordnerschluessel(a: Agent) -> str:
    """Der Arbeitsordner in vergleichbarer Form, leer ohne Angabe.

    Ob Gross- und Kleinschreibung zaehlt, entscheidet der Rechner der SITZUNG,
    nicht der eigene - im Mesh stehen beide nebeneinander.
    """
    ordner = a.cwd.strip()
    if not ordner:
        return ""
    windows = (a.system or "").lower().startswith("win") or "\\" in ordner or ordner[1:2] == ":"
    if windows:
        ordner = ordner.replace("\\", "/").casefold()
    return ordner.rstrip("/") or "/"


def gemeinsame_ordner(agenten: Iterable[Agent]) -> dict[str, list[str]]:
    """Wer mit wem im selben Arbeitsordner sitzt.

    :returns: ``kennung(a)`` auf die Namen der anderen erreichbaren Sitzungen auf
        demselben Rechner im selben Ordner. Wer allein ist, fehlt.
    """
    gruppen: dict[tuple[str, str], list[Agent]] = {}
    for a in agenten:
        ordner = _ordnerschluessel(a)
        if a.erreichbar and ordner:
            gruppen.setdefault((a.rechner.upper(), ordner), []).append(a)
    return {
        kennung(a): [b.name for b in gruppe if b is not a]
        for gruppe in gruppen.values() if len(gruppe) > 1
        for a in gruppe
    }


def fertig_geworden(alt: Bestand | None, neu: Bestand, beobachtet: set[str]) -> list[Agent]:
    """Beobachtete Sitzungen, die seit ``alt`` von der Arbeit in den Leerlauf kamen.

    :param beobachtet: Kennungen, siehe ``kennung``.
    :returns: leer bei einem unvollstaendigen Stand. Ein Name, den inzwischen eine
        andere Sitzung traegt, zaehlt nicht: deren Leerlauf ist kein Ergebnis.
    """
    if alt is None or not neu.vollstaendig:
        return []
    vorher = {kennung(a): a for a in alt.agenten if a.status in ("busy", "waiting")}
    fertig: list[Agent] = []
    for a in neu.agenten:
        davor = vorher.get(kennung(a))
        if davor is None or kennung(a) not in beobachtet or not a.erreichbar:
            continue
        gleiche = not davor.session_id or not a.session_id or davor.session_id == a.session_id
        if a.status == "idle" and gleiche:
            fertig.append(a)
    return fertig
