"""Eine Tabelle neu fuellen, ohne dass die Ansicht springt.

``DataTable.clear()`` setzt Cursor und Scrollstand auf null. Bei einer Liste, die
alle paar Sekunden neu kommt, kann man dann nicht blaettern.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from textual.widgets import DataTable


@contextmanager
def scrollstand_halten(tabelle: DataTable[Any]) -> Iterator[None]:
    """Merkt sich den Scrollstand und stellt ihn nach dem Neuzeichnen wieder her."""
    x, y = tabelle.scroll_x, tabelle.scroll_y
    yield
    if x or y:
        # Erst nach dem Neuzeichnen: vorher kennt die Tabelle ihre neue Hoehe
        # nicht und kappt den Wert. Der Cursor hat seinen eigenen Aufruf dieser
        # Art schon eingereiht, dieser kommt danach und gewinnt.
        tabelle.call_after_refresh(tabelle.scroll_to, x, y, animate=False, force=True)
