"""Einstellungen als schlichtes JSON-Dokument.

Bewusst ein reines ``dict`` und kein typisiertes Zwischenmodell: die
Bruecke dict-zu-Dataclass verlangt, dass jedes Feld an drei Stellen gepflegt
wird, und genau dort sind schon mehrfach Einstellungen nach dem Speichern
zurueckgesprungen. Hier wandert das volle Dokument durch den Dialog und wird
per Merge zurueckgeschrieben - dann kann kein Feld durchrutschen.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

VERZEICHNIS = Path.home() / ".chatterdome"
DATEI = VERZEICHNIS / "settings.json"
ZUSTIMMUNG = VERZEICHNIS / "disclaimer.json"

ALTES_VERZEICHNIS = Path.home() / ".claude-sanctuary"
"""Der Ordner vor der Umbenennung in Chatterdome am 29.09.2026."""


UEBERNOMMEN = ".uebernommen-aus-claude-sanctuary"
"""Markierung im neuen Ordner: die Uebernahme ist gelaufen und laeuft nie wieder."""


def alten_ordner_uebernehmen(alt: Path | None = None, neu: Path | None = None) -> bool:
    """Kopiert, was vom Ordner vor der Umbenennung im neuen noch fehlt. Einmalig.

    Kopieren statt verschieben: ein noch laufendes Programm alten Namens haelt
    unter Windows seine Datenbanken offen, ein Verschieben scheiterte dann
    mittendrin. Der alte Ordner bleibt liegen und kann spaeter von Hand weg.

    Eintragsweise und nicht "nur wenn der neue Ordner fehlt": das
    Absturzprotokoll legt den Ordner schon an, bevor ein Startpunkt hierher
    kommt. Am 29.09.2026 hat genau das die erste Fassung ausgehebelt - es
    stand nur ein ``fault.log`` darin, und die Uebernahme hielt den Ordner
    fuer eingerichtet. Vorhandenes im neuen Ordner wird nie ueberschrieben.

    Aufgerufen aus den Startpunkten, nicht beim Import - sonst fassten schon
    die Tests das echte Home an.

    :returns: True, wenn diesmal uebernommen wurde.
    """
    alt = alt if alt is not None else ALTES_VERZEICHNIS
    neu = neu if neu is not None else VERZEICHNIS
    marke = neu / UEBERNOMMEN
    if marke.exists() or not alt.is_dir():
        return False
    neu.mkdir(parents=True, exist_ok=True)
    for eintrag in alt.iterdir():
        ziel = neu / eintrag.name
        if ziel.exists():
            continue
        if eintrag.is_dir():
            shutil.copytree(eintrag, ziel)
        else:
            shutil.copy2(eintrag, ziel)
    marke.write_text(f"{datetime.now().isoformat(timespec='seconds')} aus {alt}\n",
                     encoding="utf-8")
    return True

VORGABEN: dict[str, Any] = {
    "language": "de",
    "theme": "textual-dark",
    # Mesh ist die Vorgabe: wer mehrere Rechner betreibt, will sie auch sehen.
    "nur_lokal": False,
    "aktualisierung_sekunden": 5,
    "log_sichtbar": True,
    "recap_offen": True,
    # Neues Terminal. "auto" heisst: das erste vorhandene nehmen.
    "terminal": "auto",
    # Befehle, die im neuen Terminal VOR Claude laufen - eine je Zeile.
    "terminal_vorbereitung": "",
    # Optionaler Pfad zu einem Skript, das vor diesen Zeilen ausgefuehrt wird.
    "terminal_skript": "",
    # Wie Claude Code auf einem Agenten-Rechner aktualisiert wird.
    "update_verfahren": "claude",
    # Verzeichnis der Gedaechtnisnotizen. Leer heisst ~/.claude/memory. Wer
    # je Projekt ein eigenes Verzeichnis fuehrt, traegt es hier ein.
    "gedaechtnis_pfad": "",
    # Tastenbelegung. Leer heisst: nach Betriebssystem (macOS klassisch, sonst
    # F-Tasten). Die Tabellen dazu stehen in tui/keymap.py.
    "keymap_style": "",
    "keymap_vim": False,
    # Eigene Belegungen, Aktion auf Tastenliste, etwa {"toggle_log": ["alt+l"]}.
    "keymap_custom": {},
    # Wie der Reiter Agenten sie zeigt: "tabelle" oder "kacheln".
    "agenten_ansicht": "tabelle",
    # Abgeschaltete Regeln der Hinweise, siehe kern/hinweise.py.
    "hinweise_aus": [],
    # Sitzungen im Roast Mode, siehe kern/eigenleben.py.
    "eigenleben": [],
    # Eigener Text fuer den Roast Mode. Leer heisst: die Vorgabe.
    "roast_text": "",
}


class Einstellungen:
    """Laedt und speichert das Einstellungsdokument."""

    def __init__(self, datei: Path | None = None) -> None:
        self._datei = datei if datei is not None else DATEI

    @property
    def datei(self) -> Path:
        return self._datei

    def laden(self) -> dict[str, Any]:
        """Liest die Datei und ergaenzt fehlende Schluessel mit den Vorgaben."""
        werte: dict[str, Any] = dict(VORGABEN)
        with contextlib.suppress(OSError, ValueError):
            werte.update(self._gespeichert())
        return werte

    def speichern(self, aenderungen: dict[str, Any]) -> Path | None:
        """Schreibt die Aenderungen ueber den vorhandenen Stand.

        :returns: die Sicherung, wenn die vorhandene Datei unlesbar war, sonst None.
            Ohne sie ersetzten die Vorgaben alles, was der Anwender eingestellt hat.
        :raises OSError: wenn die Datei da ist, sich aber nicht oeffnen laesst. Dann
            ist ihr Inhalt unbekannt und wird nicht ueberschrieben.
        """
        sicherung: Path | None = None
        werte: dict[str, Any] = dict(VORGABEN)
        try:
            werte.update(self._gespeichert())
        except FileNotFoundError:
            pass
        except ValueError:
            stempel = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            sicherung = self._datei.with_name(f"{self._datei.name}.unlesbar-{stempel}")
            shutil.copy2(self._datei, sicherung)
        werte.update(aenderungen)
        self._datei.parent.mkdir(parents=True, exist_ok=True)
        # Erst daneben schreiben, dann tauschen: wer gleichzeitig liest, sieht den
        # alten oder den neuen Stand, nie einen halben.
        neben = self._datei.with_name(f"{self._datei.name}.{os.getpid()}.tmp")
        try:
            # newline="\n": sonst schreibt Windows CRLF in die JSON-Datei.
            neben.write_text(
                json.dumps(werte, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            _tauschen(neben, self._datei)
        finally:
            neben.unlink(missing_ok=True)
        return sicherung

    def _gespeichert(self) -> dict[str, Any]:
        """Der Inhalt der Datei. ``ValueError``, wenn er kein JSON-Objekt in UTF-8 ist."""
        # utf-8-sig: Windows-Editoren setzen gern ein BOM davor.
        roh = json.loads(self._datei.read_text(encoding="utf-8-sig"))
        if not isinstance(roh, dict):
            raise ValueError(f"{self._datei.name} ist kein JSON-Objekt")
        return roh


def _tauschen(neben: Path, ziel: Path) -> None:
    """``os.replace`` mit Geduld: unter Windows scheitert es, solange jemand liest."""
    for _ in range(9):
        try:
            os.replace(neben, ziel)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(neben, ziel)
