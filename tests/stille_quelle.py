"""Eine Quelle ohne Unterprozesse, gemeinsam fuer die Tests der Oberflaeche.

Sie erfuellt das ganze Protokoll ``Quelle``. Kommt dort eine Methode dazu, faellt
das hier bei mypy auf und nicht erst als ``WorkerFailed`` in einem Test.
"""

from __future__ import annotations

from chatterdome.kern.gespraech import Abschnitt
from chatterdome.kern.modelle import Agent, Auftrag, Bestand, Busbestand, Namenspool


class StilleQuelle:
    """Liefert feste Agenten und einen festen Bus. Aenderungen merkt sie sich nur."""

    def __init__(
        self, agenten: list[Agent] | None = None, bus: Busbestand | None = None
    ) -> None:
        self.stand = Bestand(
            rechner="TESTHOST", zeit="2026-08-12T10:00:00Z", agenten=agenten or [])
        self.bus = bus or Busbestand(rechner="TESTHOST", zeit="")
        self.pool = Namenspool()
        self.auftraege: list[Auftrag] = []
        self.verlauf_fehler = ""
        self.sende_fehler = ""
        self.abschnitte: list[Abschnitt] = []
        """Antworten auf ``gespraech``, der Reihe nach. Danach kommt nichts Neues mehr."""

        self.gespraech_fragen: list[tuple[str, str, int | None, int | None]] = []
        self.gesendet: list[tuple[str, str, str]] = []
        """Je Auftrag Name, Rechner und Text."""
        self.gestoppt: list[str] = []

    def bestand(self, *, mesh: bool = False, tokens: bool = False) -> Bestand:
        return self.stand

    def namen(self) -> Namenspool:
        return self.pool

    def verlauf(self, name: str, *, session_id: str = "", seit: str = "") -> list[Auftrag]:
        return self.auftraege

    def verlauf_mit_fehler(
        self, name: str, *, session_id: str = "", seit: str = ""
    ) -> tuple[list[Auftrag], str]:
        return ([], self.verlauf_fehler) if self.verlauf_fehler else (self.auftraege, "")

    def gespraech(
        self,
        session_id: str,
        *,
        rechner: str = "",
        ab: int | None = None,
        vor: int | None = None,
    ) -> Abschnitt:
        self.gespraech_fragen.append((session_id, rechner, ab, vor))
        if self.abschnitte:
            return self.abschnitte.pop(0)
        return Abschnitt(anfang=ab or 0, ende=ab or 0)

    def bestandsverlauf(self, grenze: int = 0) -> Busbestand:
        return self.bus

    def senden(
        self,
        an: str,
        text: str,
        *,
        topic: str = "",
        quittung: bool = False,
        host: str = "",
        von: str = "",
    ) -> str:
        self.gesendet.append((an, host, text))
        return self.sende_fehler

    def stoppen(self, name: str) -> str:
        self.gestoppt.append(name)
        return ""

    def neustarten_fern(self, rechner: str, session_id: str, cwd: str = "") -> str:
        return ""

    def bildschirmfoto(self, rechner: str = "") -> tuple[str, str]:
        return "", "kein Desktop"

    def aktualisiere_claude(self, rechner: str = "", verfahren: str = "claude") -> tuple[str, str]:
        return "", "nicht im Test"
