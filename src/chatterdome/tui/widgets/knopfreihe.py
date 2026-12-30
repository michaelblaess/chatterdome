"""Knoepfe nebeneinander, solange der Platz reicht, sonst in Spalten."""

from __future__ import annotations

from textual import events
from textual.containers import Horizontal
from textual.widgets import Button

RAND = 5
"""Was ein Knopf ausser der Beschriftung braucht: je zwei Zellen, dazu der Abstand."""


class Knopfreihe(Horizontal):
    """Bricht nach dem eigenen Platz um, nicht nach der Fensterbreite.

    Der Trenner daneben laesst sich verschieben. Eine Regel, die nur die Breite
    des Terminals kennt, schob den letzten Knopf dann aus dem Bild.
    """

    def on_resize(self, event: events.Resize) -> None:
        breiten = [len(str(k.label)) + RAND for k in self.query(Button)]
        platz = event.size.width
        # Der letzte Knopf braucht keinen Abstand nach rechts.
        eng = sum(breiten) - 1 > platz
        self.set_class(eng, "-eng")
        self.set_class(eng and 3 * max(breiten, default=0) > platz, "-zwei")
