"""Der Ablauf einer Diskussion rund um den Moderator.

Frische Agenten starten und auf ihre Namen warten, moderieren, die selbst
gestarteten Fenster wieder schliessen, zusammenfassen und das Protokoll
ablegen. Kurzbefehl und Oberflaeche benutzen denselben Ablauf - frueher stand
er nur im Kurzbefehl.

Bewusst NICHT in ``kern``: der Start frischer Agenten braucht den Starter der
Oberflaeche (Terminalwahl, Startdatei), und der Kern kennt keine Oberflaeche.
"""

from __future__ import annotations

import contextlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from chatterdome.kern import absturz
from chatterdome.kern.debatte import (
    Beitrag,
    BusKanal,
    Diskussion,
    Teilnehmer,
    Verbrauch,
    als_markdown,
    endegrund,
    moderieren,
    zusammenfassen,
)
from chatterdome.kern.diskussionsarchiv import Diskussionsarchiv
from chatterdome.kern.lokale_quelle import LokaleQuelle
from chatterdome.kern.modelle import Bestand
from chatterdome.kern.prozessbaum import baum_beenden, fenster_beenden, pid_mit_argument
from chatterdome.kern.transkripte import claude_anfragen_ab, claude_transkript
from chatterdome.kern.umgebung import EIGENE_KONSOLE
from chatterdome.tui.starter import saubere_umgebung, starte_lokal

STARTFRIST = 120.0
"""Sekunden, bis eine frisch gestartete Sitzung im Bestand auftauchen muss."""

ANLAUF = 15.0
"""Nach dem Auftauchen: Zeit fuer SessionStart-Hook und Inbox-Socket."""

BLICK = 3.0
"""Sekunden zwischen zwei Blicken in den Bestand, solange Sitzungen anlaufen."""

NACHFRIST = 20.0
"""So lange sucht das Aufraeumen nach einer Sitzung, die noch nie zu sehen war."""

ZUSAMMENFASSUNG_FRIST = 240.0
"""Sekunden fuer den einmaligen Aufruf, der die Diskussion zusammenfasst."""

ZUSAMMENFASSUNG_LAEUFT = "Zusammenfassung wird erstellt ..."
"""Meldung waehrend der Zusammenfassung. Der Ablauf ist sprachneutral, die Oberflaeche
erkennt die Meldung an dieser Konstante und zeigt ihren eigenen Text."""


@dataclass
class Ergebnis:
    """Was nach dem Ablauf bleibt."""

    diskussion: Diskussion
    protokoll: Path | None = None
    """Die abgelegte Markdown-Datei, None ohne einen einzigen Beitrag."""
    fehler: str = ""
    """Warum der Ablauf nicht in die Diskussion kam oder mittendrin abbrach. Im zweiten
    Fall steht daneben auch ein ``protokoll``."""


def rechner() -> str:
    """Der eigene Rechnername wie im Bus."""
    # COMPUTERNAME zuerst, weil node() Suffixe wie .local liefern kann.
    return (os.environ.get("COMPUTERNAME") or platform.node().split(".")[0]).upper()


def ablage() -> Path:
    """Arbeitsordner der Diskussionen und Ablage der Protokolle.

    Immer derselbe Ordner: Claude Code fragt nur beim ersten Mal, ob man ihm
    vertraut. Ein neuer Ordner je Diskussion haette die Abfrage jedes Mal.
    """
    ordner = Path.home() / ".claude" / "bus" / rechner() / "diskussionen"
    ordner.mkdir(parents=True, exist_ok=True)
    return ordner


def laufende(quelle: LokaleQuelle) -> dict[str, str]:
    """Laufende Agenten als Sitzungskennung auf Namen."""
    return {a.session_id: a.name for a in quelle.bestand().agenten if a.session_id}


@dataclass
class Start:
    """Eine selbst gestartete Sitzung.

    Die Kennung vergibt der Ablauf (``claude --session-id``) und erkennt die Sitzung
    allein daran. Bis zum 30.12.2026 galt als eigene, was seit dem Start neu im
    Bestand stand - auch ein Fenster, das der Anwender nebenbei geoeffnet hatte. Das
    wurde dann mit zur Diskussion gezwungen und am Ende beendet.
    """

    wunsch: str = ""
    """Der gewuenschte Name, leer fuer "aus dem Pool"."""
    kennung: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    """Der tatsaechlich vergebene Name, leer solange die Sitzung nie zu sehen war."""


def erfassen(quelle: LokaleQuelle, starts: list[Start]) -> Bestand:
    """Traegt die Namen der Sitzungen ein, die im Bestand stehen.

    Ein Name, der einmal da war, bleibt: eine gescheiterte Abfrage ist kein
    Beleg dafuer, dass die Sitzung weg ist.
    """
    bestand = quelle.bestand()
    namen = {a.session_id: a.name for a in bestand.agenten if a.session_id}
    for start in starts:
        start.name = namen.get(start.kennung, start.name)
    return bestand


def warte_auf(quelle: LokaleQuelle, starts: list[Start], stopp: threading.Event) -> bool:
    """Wartet, bis alle gestarteten Sitzungen im Bestand stehen.

    :returns: False nach ``STARTFRIST`` oder einem Stopp.
    """
    ende = time.monotonic() + STARTFRIST
    while True:
        erfassen(quelle, starts)
        if all(s.name for s in starts):
            return True
        if time.monotonic() >= ende or stopp.wait(BLICK):
            return False


def ohne_kontext(ordner: Path, *, hooks: bool = True) -> tuple[list[str], dict[str, str]]:
    """Claude-Argumente und Umgebung fuer eine Sitzung ohne CLAUDE.md und Memory.

    Nicht ``--bare``: das laesst auch alle Hooks weg (kein Name, kein Socket,
    also kein Bus) und liest kein OAuth. Stattdessen die drei dokumentierten
    Stellschrauben aus code.claude.com/docs/en/memory.md. Am 28.09.2026 mit
    einer Kontrollsitzung gegengeprueft. Die Einstellungen gehen als Datei
    hinein, weil JSON mit Anfuehrungszeichen den Weg durch die .cmd-Startdatei
    nicht heil uebersteht.
    """
    global_md = Path.home() / ".claude" / "CLAUDE.md"
    einstellungen: dict[str, object] = {
        "autoMemoryEnabled": False,
        # Beide Schreibweisen, weil die Doku von Glob-Mustern auf absolute
        # Pfade spricht und offen laesst, wie Windows-Trenner verglichen werden.
        "claudeMdExcludes": [str(global_md), global_md.as_posix()],
    }
    if not hooks:
        # Nur fuer Einmal-Aufrufe. Eine Diskussionssitzung braucht ihre Hooks,
        # sonst hat sie weder Namen noch Socket.
        einstellungen["disableAllHooks"] = True
    datei = ordner / ("ohne-kontext.json" if hooks else "ohne-kontext-ohne-hooks.json")
    datei.write_text(json.dumps(einstellungen, indent=2) + "\n", encoding="utf-8", newline="\n")
    return ["--settings", str(datei)], {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


def _json_antwort(ausgabe: str) -> tuple[str, Verbrauch]:
    """Zerlegt die Ausgabe von ``claude -p --output-format json`` in Text und Verbrauch.

    Aufbau am 28.09.2026 mit einem echten Aufruf geprueft: ``result`` traegt
    den Text, ``usage`` die vier Token-Arten wie im Transkript. Ist die Ausgabe
    kein JSON, gilt sie als reiner Text - dann eben ohne Verbrauch.
    """
    try:
        daten = json.loads(ausgabe)
    except ValueError:
        return ausgabe.strip(), Verbrauch()
    if not isinstance(daten, dict):
        return ausgabe.strip(), Verbrauch()
    nutzung = daten.get("usage")
    verbrauch = Verbrauch()
    if isinstance(nutzung, dict):
        def zahl(schluessel: str) -> int:
            wert = nutzung.get(schluessel)
            return wert if isinstance(wert, int) else 0
        verbrauch = Verbrauch(
            neu=zahl("input_tokens") + zahl("cache_creation_input_tokens"),
            cache=zahl("cache_read_input_tokens"),
            aus=zahl("output_tokens"),
        )
    return str(daten.get("result") or "").strip(), verbrauch


def claude_einmal(auftrag: str, ordner: Path, modell: str = "") -> tuple[str, str, Verbrauch]:
    """Ein einmaliger ``claude -p``-Aufruf ohne Fenster, ohne Bus und ohne eigenen Kontext.

    Der Auftrag geht ueber stdin, nicht als Argument: der Wrapper claude.cmd
    wuerde ihn sonst am ersten Zeilenumbruch abschneiden, wie es bei
    chatterdome.CMD geschehen ist. Hooks sind abgeschaltet, sonst vergaebe der
    Namens-Hook dem Einmal-Aufruf einen Namen aus dem Pool.

    :returns: ``(text, "", verbrauch)`` bei Erfolg, sonst ``("", grund, Verbrauch())``.
    """
    claude = os.environ.get("CLAUDE_CODE_EXECPATH") or shutil.which("claude") or "claude"
    argumente, umgebung = ohne_kontext(ordner, hooks=False)
    befehl = [claude, "-p", *argumente, "--output-format", "json",
              "--disallowedTools", "WebSearch", "WebFetch", "Bash", "Read", "Write", "Edit"]
    if modell:
        befehl += ["--model", modell]
    try:
        prozess = subprocess.Popen(  # fester Befehl, keine Shell
            befehl,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**saubere_umgebung(), **umgebung},
            cwd=str(ordner),
            creationflags=EIGENE_KONSOLE,
            start_new_session=sys.platform != "win32",
        )
    except OSError as fehler:
        return "", str(fehler), Verbrauch()
    try:
        ausgabe, fehlerausgabe = prozess.communicate(auftrag, timeout=ZUSAMMENFASSUNG_FRIST)
    except subprocess.TimeoutExpired:
        # Nicht subprocess.run mit timeout: das beendet nur den Wrapper claude.CMD
        # und wartet dann auf das Programm darunter, bis es von selbst fertig ist.
        return "", f"Zeitüberschreitung nach {ZUSAMMENFASSUNG_FRIST:.0f} s", Verbrauch()
    except OSError as fehler:
        return "", str(fehler), Verbrauch()
    finally:
        if prozess.poll() is None:
            baum_beenden(prozess)
            with contextlib.suppress(subprocess.TimeoutExpired, OSError, ValueError):
                prozess.communicate(timeout=5)
    if prozess.returncode != 0:
        grund = (fehlerausgabe or ausgabe).strip()[:500] or f"Exit-Code {prozess.returncode}"
        return "", grund, Verbrauch()
    text, verbrauch = _json_antwort(ausgabe)
    return text, "", verbrauch


class Verbrauchszaehler:
    """Zaehlt die Tokens der Teilnehmer seit Beginn der Diskussion.

    Gemerkt wird je Sitzung die Groesse ihres Transkripts beim Eintritt,
    gezaehlt wird nur, was danach dazukam. Eine frisch gestartete Sitzung
    zaehlt ab Byte 0, ihr Anlauf gehoert ja zur Diskussion. Tut ein laufender
    Agent nebenher anderes, zaehlt das mit - die Zahl ist also eher zu hoch
    als zu niedrig.
    """

    def __init__(self, wurzel: Path | None = None) -> None:
        self._wurzel = wurzel
        self._versatz: dict[str, int] = {}

    def merken(self, sitzung: str, *, frisch: bool = False) -> None:
        if not sitzung or sitzung in self._versatz:
            return
        datei = claude_transkript(sitzung, self._wurzel)
        groesse = 0
        if datei is not None and not frisch:
            try:
                groesse = datei.stat().st_size
            except OSError:
                groesse = 0
        self._versatz[sitzung] = groesse

    def stand(self) -> Verbrauch:
        summe = Verbrauch()
        for sitzung, versatz in self._versatz.items():
            datei = claude_transkript(sitzung, self._wurzel)
            if datei is None:
                continue
            for a in claude_anfragen_ab(datei, versatz):
                summe = summe + Verbrauch(a.frisch + a.cache_neu, a.cache_gelesen, a.aus)
        return summe


def aufraeumen(quelle: LokaleQuelle, starts: list[Start]) -> list[str]:
    """Beendet die selbst gestarteten Sitzungen samt ihrem Fenster, und nur die.

    Gesucht wird ueber die Kennung, nie ueber den Namen. Erst das ganze Fenster,
    weil ``stop`` allein unter Windows die Mausverfolgung eingeschaltet laesst,
    siehe ``kern.prozessbaum``. Findet sich die Startdatei nicht, bleibt ``stop``
    als Rueckfall. Das kennt nur Namen, deshalb nur bei einem eindeutigen.

    Eine Sitzung, die noch nie zu sehen war, bekommt ``NACHFRIST`` Sekunden: ihr
    Fenster ist offen, und nach dem Ablauf wuesste niemand mehr, dass es uns gehoert.

    :returns: je Sitzung, die sich nicht beenden liess, eine Meldung.
    """
    if not starts:
        return []
    ende = time.monotonic() + NACHFRIST
    bestand = erfassen(quelle, starts)
    while time.monotonic() < ende and not (
        bestand.vollstaendig and all(s.name for s in starts)
    ):
        time.sleep(BLICK)
        bestand = erfassen(quelle, starts)

    meldungen: list[str] = []
    for start in starts:
        agent = next((a for a in bestand.agenten if a.session_id == start.kennung), None)
        if agent is None and start.name and bestand.vollstaendig:
            continue  # lief und ist schon beendet
        name = start.name or start.wunsch or "Neue Sitzung"
        pid = agent.pid if agent is not None and agent.pid else pid_mit_argument(start.kennung)
        grund = fenster_beenden(pid) if pid else "nicht im Bestand aufgetaucht"
        if not grund:
            continue
        gleiche = [a for a in bestand.agenten if agent is not None and a.name == agent.name
                   and a.rechner == agent.rechner]
        if agent is not None and len(gleiche) == 1 and bestand.vollstaendig:
            fehler = quelle.stoppen(agent.name)
            if not fehler:
                continue
            grund = f"{grund}; {fehler}"
        meldungen.append(f"{name}: {grund} - das Fenster bitte von Hand schließen, falls es "
                         "noch offen ist")
    return meldungen


def ausfuehren(
    diskussion: Diskussion,
    neu: list[Teilnehmer],
    *,
    ohne_eigenen_kontext: bool = False,
    wiederbeleben: list[Teilnehmer] | None = None,
    melden: Callable[[str], None] = lambda _text: None,
    beim_beitrag: Callable[[Beitrag], None] | None = None,
    beim_wort: Callable[[Teilnehmer, int], None] | None = None,
    beim_start: Callable[[Diskussion], None] | None = None,
    beim_verbrauch: Callable[[Verbrauch], None] | None = None,
    beim_vorbereiten: Callable[[list[Teilnehmer]], None] | None = None,
    stopp: threading.Event | None = None,
    quelle: LokaleQuelle | None = None,
    archiv: Diskussionsarchiv | None = None,
    protokoll: Path | None = None,
    zaehler: Verbrauchszaehler | None = None,
) -> Ergebnis:
    """Fuehrt eine Diskussion aus, neu oder fortgesetzt. Blockiert, gehoert in einen Thread.

    :param diskussion: mit den laufenden Agenten als Teilnehmer, die frischen fehlen noch.
        Beim Fortsetzen steht das bisherige Protokoll schon darin und ``runden`` ist
        die neue Gesamtzahl.
    :param neu: je frische Sitzung ein Teilnehmer, dessen Name ein Platzhalter ist.
        Seite und Rolle werden auf die tatsaechlich vergebenen Namen uebertragen.
    :param ohne_eigenen_kontext: frische Sitzungen ohne eigene CLAUDE.md und Memory.
    :param wiederbeleben: Teilnehmer aus ``diskussion``, deren Sitzung nicht mehr
        laeuft. Sie werden unter ihrem Namen neu gestartet.
    :param melden: Fortschrittsmeldungen ausserhalb der Beitraege.
    :param beim_wort: siehe ``moderieren``.
    :param beim_start: bekommt die Diskussion, sobald alle Teilnehmer ihre Namen haben.
    :param beim_verbrauch: bekommt nach jedem Beitrag den Verbrauch der ganzen Diskussion.
    :param archiv: wohin gespeichert wird, None fuer das Archiv im Einstellungsordner.
    :param protokoll: die Markdown-Datei einer fortgesetzten Diskussion, sonst eine neue.
    """
    quelle = quelle or LokaleQuelle()
    stopp = stopp or threading.Event()
    archiv = archiv or Diskussionsarchiv()
    zaehler = zaehler or Verbrauchszaehler()
    eigener = rechner()
    ordner = ablage()
    starts: list[Start] = []
    datei: Path | None = None
    basis = diskussion.verbrauch
    if not diskussion.beginn:
        diskussion.beginn = datetime.now().isoformat(timespec="seconds")
        diskussion.ohne_kontext = ohne_eigenen_kontext

    def hier(teilnehmer: Teilnehmer) -> bool:
        return not teilnehmer.rechner or teilnehmer.rechner.upper() == eigener

    # Ein Fenster geht nur auf diesem Rechner auf. Einen fernen Teilnehmer hier
    # unter seinem Namen zu starten, waere eine andere Sitzung.
    wieder = [t for t in wiederbeleben or [] if hier(t)]

    def sichern(protokoll_pfad: str = "") -> None:
        # Das Archiv darf die Diskussion nie aufhalten - ein Fehler wird gemeldet.
        try:
            archiv.speichern(diskussion, protokoll_pfad)
        except (sqlite3.Error, OSError) as fehler:
            melden(f"Archiv: {fehler}")

    def ablegen() -> None:
        """Schreibt das Protokoll. Mehrfach gerufen, immer in dieselbe Datei."""
        nonlocal datei
        ziel = datei or protokoll or ordner / f"{datetime.now():%Y%m%d-%H%M%S}.md"
        try:
            ziel.write_text(als_markdown(diskussion), encoding="utf-8", newline="\n")
            datei = ziel
        except OSError as fehler:
            melden(f"Protokoll: {fehler}")
        sichern(str(datei or ""))

    def nach_beitrag(beitrag: Beitrag) -> None:
        diskussion.verbrauch = basis + zaehler.stand()
        sichern()
        if beim_beitrag is not None:
            beim_beitrag(beitrag)
        if beim_verbrauch is not None:
            beim_verbrauch(diskussion.verbrauch)

    def sitzungen_merken() -> None:
        """Modell und Sitzungskennung aus dem Bestand, soweit er sie kennt."""
        eigene = [a for a in quelle.bestand().agenten if a.rechner.upper() == eigener]
        nach_kennung = {a.session_id: a for a in eigene if a.session_id}
        nach_name = {a.name.lower(): a for a in eigene}
        frisch = {s.kennung for s in starts}
        for teilnehmer in diskussion.teilnehmer:
            if not hier(teilnehmer):
                continue
            agent = (nach_kennung.get(teilnehmer.sitzung) if teilnehmer.sitzung in frisch
                     else nach_name.get(teilnehmer.name.lower()))
            if agent is not None:
                teilnehmer.modell = agent.modell or teilnehmer.modell
                teilnehmer.sitzung = agent.session_id or teilnehmer.sitzung

    def frische_starten() -> str:
        """Startet die fehlenden Sitzungen und traegt sie ein. Liefert den Grund, wenn nicht."""
        # Ohne Vorbereitung braucht niemand die Websuche - beim Fortsetzen
        # steht sie schon im Protokoll.
        ohne_web = not diskussion.recherche or diskussion.gespielte_runden > 0
        wuensche = [t.name for t in wieder] + [""] * len(neu)
        for wunsch in wuensche:
            if stopp.is_set():
                break
            start = Start(wunsch)
            argumente, umgebung = ohne_kontext(ordner) if ohne_eigenen_kontext else ([], {})
            argumente = ["--session-id", start.kennung, *argumente]
            if diskussion.modell:
                argumente = [*argumente, "--model", diskussion.modell]
            if ohne_web:
                # Bei frischen Sitzungen hart gesperrt, bei laufenden Agenten
                # bleibt es bei der Bitte in der Anweisung.
                argumente = [*argumente, "--disallowedTools", "WebSearch", "WebFetch"]
            fehler = starte_lokal(
                wunsch, verzeichnis=str(ordner), claude_argumente=argumente, umgebung=umgebung
            )
            if fehler:
                return f"Start fehlgeschlagen: {fehler}"
            starts.append(start)
        if not stopp.is_set():
            melden(f"{len(wuensche)} Sitzung(en) gestartet, warte auf die Namen ...")
            if not warte_auf(quelle, starts, stopp) and not stopp.is_set():
                da = sum(1 for s in starts if s.name)
                return (f"Nach {STARTFRIST:.0f} s erst {da} von {len(wuensche)} "
                        "Sitzungen im Bestand.")
        # Kurz warten, damit Hook und Inbox-Socket stehen - aber abbrechbar.
        if stopp.wait(ANLAUF):
            diskussion.ende = endegrund("discussion.end_stopped", "von Hand gestoppt")
            return "Vor dem Start gestoppt."
        # Noch einmal: der Hook kann den Namen erst nach dem Auftauchen setzen.
        erfassen(quelle, starts)
        for teilnehmer, start in zip(wieder, starts, strict=False):
            if start.name.lower() != teilnehmer.name.lower():
                melden(f"{start.name} übernimmt für {teilnehmer.name}")
            teilnehmer.name, teilnehmer.sitzung = start.name, start.kennung
        diskussion.teilnehmer = diskussion.teilnehmer + [
            Teilnehmer(start.name, t.rolle, t.seite, sitzung=start.kennung)
            for start, t in zip(starts[len(wieder):], neu, strict=True)
        ]
        return ""

    def fuehren() -> str:
        """Alles bis zum letzten Wort. Liefert den Grund, wenn es nicht dazu kam."""
        if wieder or neu:
            fehler = frische_starten()
            if fehler:
                return fehler
        sitzungen_merken()
        frisch = {s.kennung for s in starts}
        for teilnehmer in diskussion.teilnehmer:
            zaehler.merken(teilnehmer.sitzung, frisch=teilnehmer.sitzung in frisch)
        namen = ", ".join(t.name for t in diskussion.teilnehmer)
        melden(f'Diskussion: "{diskussion.thema}" mit {namen}')
        sichern()
        if beim_start is not None:
            beim_start(diskussion)
        moderieren(diskussion, BusKanal(quelle, eigener, diskussion.teilnehmer),
                   beim_beitrag=nach_beitrag, beim_wort=beim_wort,
                   beim_vorbereiten=beim_vorbereiten, stopp=stopp)
        return ""

    def abgebrochen(ausnahme: Exception) -> str:
        absturz.absturz(ausnahme)
        return f"Ablauf abgebrochen: {type(ausnahme).__name__}: {ausnahme}"

    fehler = ""
    try:
        try:
            fehler = fuehren()
        except Exception as ausnahme:  # endet als Ergebnis, sonst fehlte der Oberflaeche der Grund
            fehler = abgebrochen(ausnahme)
            diskussion.ende = diskussion.ende or fehler
        # Vor dem Aufraeumen: eine frische Sitzung nennt ihr Modell erst nach
        # der ersten Antwort, und danach ist sie weg.
        with contextlib.suppress(Exception):
            sitzungen_merken()
            diskussion.verbrauch = basis + zaehler.stand()
        # Und vor der Zusammenfassung: die dauert Minuten, und was bis hierher
        # gesagt wurde, soll sie nicht mitreissen.
        if diskussion.beitraege:
            ablegen()
    finally:
        try:
            for meldung in aufraeumen(quelle, starts):
                melden(f"Nicht beendet: {meldung}")
        except Exception as ausnahme:
            fehler = fehler or abgebrochen(ausnahme)
    if fehler:
        return Ergebnis(diskussion, protokoll=datei, fehler=fehler)

    try:
        diskussion.verbrauch = basis + zaehler.stand()
        if any(b.art in ("beitrag", "schlusswort") for b in diskussion.beitraege):
            melden(ZUSAMMENFASSUNG_LAEUFT)
            extra = Verbrauch()

            def modell(auftrag: str) -> tuple[str, str]:
                nonlocal extra
                text, grund, extra = claude_einmal(auftrag, ordner, diskussion.modell)
                return text, grund

            grund = zusammenfassen(diskussion, modell)
            diskussion.verbrauch = diskussion.verbrauch + extra
            if grund:
                melden(f"Keine Zusammenfassung: {grund}")
        if beim_verbrauch is not None:
            beim_verbrauch(diskussion.verbrauch)
        ablegen()
    except Exception as ausnahme:
        return Ergebnis(diskussion, protokoll=datei, fehler=abgebrochen(ausnahme))
    return Ergebnis(diskussion, protokoll=datei)
