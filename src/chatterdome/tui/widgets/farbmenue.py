"""Kontextmenue, in dem einzelne Eintraege eine Farbe tragen."""

from __future__ import annotations

from collections.abc import Mapping

from rich.text import Text
from textual.widgets import OptionList
from textual_widgets import ContextMenuItem, ContextMenuScreen


class FarbMenue(ContextMenuScreen):
    """Wie ``ContextMenuScreen``, der kennt selbst keine Farben."""

    def __init__(
        self,
        items: list[ContextMenuItem],
        at: tuple[int, int] | None = None,
        *,
        farben: Mapping[str, str],
    ) -> None:
        """
        :param items: Die Eintraege.
        :param at: Wo das Menue erscheint.
        :param farben: Rich-Stil je Kennung eines Eintrags.
        """
        super().__init__(items, at)
        self._farben = farben

    def on_mount(self) -> None:
        # Das on_mount der Basis laeuft trotzdem: Textual ruft jedes in der MRO.
        liste = self.query_one(OptionList)
        for schluessel, stil in self._farben.items():
            option = liste.get_option(schluessel)
            if not option.disabled and isinstance(option.prompt, Text):
                text = option.prompt.copy()
                text.stylize(stil)
                liste.replace_option_prompt(schluessel, text)
