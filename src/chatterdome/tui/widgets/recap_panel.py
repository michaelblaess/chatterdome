"""Der Recap ueber dem Verlauf: woran die Sitzung sitzt und wo sie steht."""

from __future__ import annotations

from typing import Any

from rich.table import Table
from rich.text import Text
from textual.events import Click
from textual.message import Message
from textual.widgets import Static

from chatterdome.i18n import format_time, t
from chatterdome.kern.gespraech import Recap


class RecapPanel(Static):
    """Ein Kasten, der sich mit einem Klick auf eine Zeile einklappen laesst."""

    class Umgeschaltet(Message):
        def __init__(self, offen: bool) -> None:
            super().__init__()
            self.offen = offen

    def __init__(self, *, offen: bool = True, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._recap = Recap()
        self._offen = offen
        self.klartext = ""

    def on_mount(self) -> None:
        self._zeichnen()

    def zeigen(self, recap: Recap) -> None:
        if recap != self._recap:
            self._recap = recap
            self._zeichnen()

    def on_click(self, event: Click) -> None:
        if event.button != 1:
            return
        self._offen = not self._offen
        self._zeichnen()
        self.post_message(self.Umgeschaltet(self._offen))

    def _zeilen(self) -> list[tuple[str, str]]:
        r = self._recap
        dateien = ", ".join(r.dateien)
        if r.weitere_dateien:
            dateien = t("recap.more_files", dateien=dateien, anzahl=r.weitere_dateien)
        zeilen = [
            (t("recap.task"), r.auftrag),
            (t("recap.state"), r.stand),
            (t("recap.question"), r.frage),
            (t("recap.files"), dateien),
        ]
        return [(name, wert) for name, wert in zeilen if wert]

    def _zeichnen(self) -> None:
        # Ueber eine Klasse, nicht ueber display: das stoeche die Regeln fuer niedrige Fenster.
        self.set_class(not self._recap, "-leer")
        zeilen = self._zeilen()
        self.klartext = "\n".join(f"{name}: {wert}" for name, wert in zeilen)
        self.set_class(not self._offen, "-zu")
        zeit = self._recap.stand_zeit
        self.border_title = f"{t('recap.title')} {format_time(zeit) if zeit else ''}".strip()
        self.tooltip = t("recap.collapse") if self._offen else t("recap.expand")
        if not self._offen:
            kurz = Text(self._recap.stand or self._recap.auftrag, no_wrap=True, overflow="ellipsis")
            self.update(kurz)
            return
        tabelle = Table.grid(padding=(0, 1))
        tabelle.add_column(no_wrap=True, style="bold")
        tabelle.add_column(ratio=1)
        for name, wert in zeilen:
            tabelle.add_row(Text(name), Text(wert))
        self.update(tabelle)
