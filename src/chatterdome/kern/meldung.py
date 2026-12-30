"""Eine Meldung aufs Handy, ueber den Kurzbefehl ``chatterdome notify``.

Der Versand liegt in ``skills/operator/meldung.mjs``, damit Hook und Oberflaeche
denselben Weg und dieselbe Einstellung benutzen. Ohne Einstellung ist er aus.

In Titel und Text gehoeren nur Agentenname, Rechner und Anlass - nie ein Auftrag,
ein Befehl, ein Pfad oder eine Antwort: die Meldung geht an einen fremden Dienst.
"""

from __future__ import annotations

from chatterdome.kern.lokale_quelle import LokaleQuelle

ZEITGRENZE = 10.0
"""Sekunden. Der Versand selbst hat 5 s, dazu kommt der Start von Node."""


def melde(titel: str, text: str, quelle: LokaleQuelle | None = None) -> str:
    """Schickt eine Meldung. Blockiert bis zu ``ZEITGRENZE``, gehoert in einen Thread.

    :param quelle: nur fuer Tests, sonst der Kurzbefehl dieses Rechners.
    :returns: leer, wenn sie hinausging oder nichts eingestellt ist, sonst der Grund.
    """
    return (quelle or LokaleQuelle()).melden(titel, text, ZEITGRENZE)
