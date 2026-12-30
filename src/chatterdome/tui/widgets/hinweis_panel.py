"""Die Hinweise unter der Agentenliste."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, ClassVar

from rich.text import Text
from textual import events
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Static

from chatterdome.i18n import format_time, t
from chatterdome.kern import hinweise as regeln
from chatterdome.kern.hinweise import HOECHSTENS, Hinweis
from chatterdome.kern.modelle import Agent
from chatterdome.tui.widgets.agenten_anzeige import _alter, _tokens

NAMEN_HOECHSTENS = 3
ORDNER_HOECHSTENS = 15


def hinweistext(h: Hinweis, name: Callable[[Agent], str]) -> str:
    """Der Satz zu einem Befund, immer mit der gemessenen Zahl."""
    if h.regel == regeln.LIMIT:
        # Weiter weg als heute zeigt format_time von selbst das Datum mit.
        bis = format_time(datetime.fromtimestamp(h.bis, UTC).isoformat()) if h.bis else "?"
        return t(f"hint.limit_{h.fenster}", prozent=round(h.prozent), bis=bis, anzahl=h.arbeitend)

    if h.regel == regeln.WISSEN:
        notizen = sum(u.notizen for u in h.ordner)
        if len(h.ordner) == 1:
            return t("hint.wissen_eins", notizen=notizen, ordner=h.ordner[0].name)
        return t("hint.wissen", notizen=notizen, anzahl=len(h.ordner))

    def eintrag(a: Agent) -> str:
        if h.regel == regeln.WARTET:
            return f"{name(a)} ({_alter(a.letzte_zeit)})"
        if h.regel in (regeln.VERWAIST, regeln.KONTEXT) and a.kontext:
            return f"{name(a)} ({_tokens(a.kontext)})"
        return name(a)

    namen = ", ".join(eintrag(a) for a in h.agenten[:NAMEN_HOECHSTENS])
    rest = len(h.agenten) - NAMEN_HOECHSTENS
    if rest > 0:
        namen = t("hint.more_names", namen=namen, anzahl=rest)
    ordner = h.agenten[0].cwd.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return t(f"hint.{h.regel}", namen=namen, ordner=ordner)


def _tooltip(h: Hinweis) -> str:
    if h.regel != regeln.WISSEN:
        return t("hint.tip")
    zeilen = [f"{u.notizen:>4}  {u.name}" for u in h.ordner[:ORDNER_HOECHSTENS]]
    rest = len(h.ordner) - ORDNER_HOECHSTENS
    if rest > 0:
        zeilen.append(t("hint.more", anzahl=rest))
    return "\n".join([t("hint.tip_wissen"), "", *zeilen])


class HinweisZeile(Static, can_focus=True):
    """Ein Hinweis. Klick oder Enter springt zur Sitzung, Rechtsklick zeigt mehr."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "springen", show=False)]

    class Angeklickt(Message):
        def __init__(self, hinweis: Hinweis) -> None:
            super().__init__()
            self.hinweis = hinweis

    class MenueGewuenscht(Message):
        def __init__(self, hinweis: Hinweis, bei: tuple[int, int]) -> None:
            super().__init__()
            self.hinweis = hinweis
            self.bei = bei

    def __init__(self, hinweis: Hinweis, text: str) -> None:
        # Als Text, nicht als Markup: Namen und Ordner kommen von aussen.
        super().__init__(Text(f"• {text}"), classes="hinweis")
        self.hinweis = hinweis
        self.klartext = text
        self.tooltip = Text(_tooltip(hinweis))

    def action_springen(self) -> None:
        self.post_message(self.Angeklickt(self.hinweis))

    def on_click(self, event: events.Click) -> None:
        if event.button == 3:
            self.post_message(self.MenueGewuenscht(
                self.hinweis, (event.screen_x, event.screen_y)))
        elif event.button == 1:
            self.action_springen()


class HinweisPanel(Vertical):
    """Zeigt die dringendsten Hinweise und verschwindet, wenn es keine gibt."""

    DEFAULT_CSS = """
    HinweisPanel {
        height: auto;
    }
    HinweisPanel.-leer {
        display: none;
    }
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._texte: list[tuple[str, str]] = []
        self.add_class("-leer")

    def zeigen(self, hinweise: list[Hinweis], name: Callable[[Agent], str]) -> None:
        gezeigt = hinweise[:HOECHSTENS]
        texte = [(h.regel, hinweistext(h, name)) for h in gezeigt]
        rest = len(hinweise) - len(gezeigt)
        titel = t("hint.title")
        self.border_title = f"{titel} ({t('hint.more', anzahl=rest)})" if rest else titel
        self.set_class(not gezeigt, "-leer")
        if texte == self._texte:
            # Nur die Daten erneuern: ein Neuaufbau naehme der Zeile alle paar
            # Sekunden den Fokus und die Maus.
            for zeile, h in zip(self.query(HinweisZeile), gezeigt, strict=False):
                zeile.hinweis = h
            return
        self._texte = texte
        alt = [z.hinweis.regel for z in self.query(HinweisZeile) if z.has_focus]
        self._neu(gezeigt, [text for _, text in texte], alt[0] if alt else "")

    def _neu(self, gezeigt: list[Hinweis], texte: list[str], fokus: str) -> None:
        zeilen = [HinweisZeile(h, text) for h, text in zip(gezeigt, texte, strict=True)]
        with self.app.batch_update():
            self.query(HinweisZeile).remove()
            self.mount(*zeilen)
        for zeile in zeilen:
            if zeile.hinweis.regel == fokus:
                zeile.focus()
