"""Steuerzeichen aus Fremdtext entfernen, bevor er ans Terminal geht.

Textual reicht ESC-Folgen in Zellen, Texten und Markdown unveraendert durch. Ein
Transkript oder eine Bus-Nachricht koennte damit etwa die Zwischenablage setzen
(OSC 52). Gefiltert wird dort, wo der Text hereinkommt, nicht je Widget.
"""

from __future__ import annotations

import re
from typing import Any

_STEUERZEICHEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def ohne_steuerzeichen(text: str) -> str:
    """Entfernt Steuerzeichen bis auf Tabulator und Zeilenumbruch."""
    return _STEUERZEICHEN.sub("", text)


def bereinigt(wert: Any) -> Any:
    """Wendet ``ohne_steuerzeichen`` auf alle Texte einer JSON-Struktur an."""
    if isinstance(wert, str):
        return ohne_steuerzeichen(wert)
    if isinstance(wert, list):
        return [bereinigt(teil) for teil in wert]
    if isinstance(wert, dict):
        return {schluessel: bereinigt(teil) for schluessel, teil in wert.items()}
    return wert
