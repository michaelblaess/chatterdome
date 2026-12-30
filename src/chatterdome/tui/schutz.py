"""Fremdtext fuer Ziele entschaerfen, die Markup auswerten.

Fremdtext ist alles, was nicht aus den Sprachdateien stammt: der letzte Prompt
einer Sitzung, ein Ordnerpfad, eine Bus-Nachricht, die Fehlerausgabe eines
Unterprozesses. Eine eckige Klammer darin ist fuer rich keine Klammer, sondern
ein Auszeichnungsbefehl - ``[/usage-Screenshot]`` schliesst ein Element, das nie
geoeffnet wurde, und rich wirft einen ``MarkupError``.

Am 12.08.2026 hat genau das die Oberflaeche umgebracht: der Text stand als
letzter Prompt in der Agententabelle, der Fehler fiel erst beim Neuberechnen der
Inhaltshoehe auf (also beim Ziehen einer Trennlinie), und der Fehlerdialog von
textual-widgets ist am selben Text ein zweites Mal gestorben.

Der Schutz gehoert deshalb an den Kanal - an die eine Stelle, durch die der
Fremdtext ins Widget geht - und nicht an jedes einzelne Feld. Feld fuer Feld war
der Zustand davor, und dabei blieben vier Stellen unbemerkt offen.

ZWEI ZIELE, ZWEI WEGE. Rich und Textual lesen Auszeichnungen verschieden:
``rich.markup.escape`` maskiert nur, was Rich als Element erkennt. Textual liest
mehr - ``[ @click=app.quit]`` blieb trotz ``klartext`` anklickbar, ``[WARN]`` und
``[PROJ-1]`` verschwanden aus der Anzeige (30.12.2026).

- ``klartext`` NUR fuer Rich-Ziele, also das LogPanel.
- ``woertlich`` und ``Vorlage`` fuer alles, was Textual zeichnet: Static, Hinweise,
  Rahmentitel. Dort geht der Fremdtext als ``Content`` hinein und wird nie gelesen.
"""

from __future__ import annotations

from rich.markup import escape
from textual.content import Content

from chatterdome.kern.steuerzeichen import ohne_steuerzeichen


def klartext(text: str) -> str:
    """Gibt den Text so zurueck, dass RICH-Ziele ihn woertlich anzeigen."""
    return escape(ohne_steuerzeichen(text))


def woertlich(text: str) -> Content:
    """Der Text fuer Textual-Ziele, ohne dass eine Klammer darin etwas bedeutet."""
    return Content(ohne_steuerzeichen(text))


def woertlich_oder_nichts(text: str | None) -> Content | None:
    """Wie ``woertlich``, laesst ``None`` aber durch.

    Ein Hinweisfeld erwartet ``None``, wenn es nichts anzuzeigen gibt - ein
    leerer Text ergaebe stattdessen ein leeres Kaestchen am Mauszeiger.
    """
    return None if text is None else woertlich(text)


class Vorlage:
    """Sammelt Fremdtext fuer eine Zeichenkette mit eigenen Auszeichnungen.

    ``fremd`` gibt einen Platzhalter zurueck, der in die Zeichenkette kommt.
    Textual setzt den Text erst ein, wenn die Auszeichnungen schon gelesen sind.
    """

    def __init__(self) -> None:
        self._werte: dict[str, str] = {}

    def fremd(self, text: str) -> str:
        """Merkt sich den Text und liefert den Platzhalter dafuer."""
        schluessel = f"fremd{len(self._werte)}"
        self._werte[schluessel] = ohne_steuerzeichen(text)
        return f"${schluessel}"

    def inhalt(self, markup: str) -> Content:
        """Liest die Auszeichnungen und setzt den Fremdtext woertlich ein."""
        return Content.from_markup(markup, **self._werte)
