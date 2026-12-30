"""Kopf-Panel mit den Eckdaten, vier thematische Spalten zu je vier Zeilen."""

from __future__ import annotations

import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from textual.content import Content
from textual_widgets import InfoHeader, InfoItem

from chatterdome.i18n import format_datetime, t
from chatterdome.kern import umgebung
from chatterdome.kern.modelle import Bestand, Limits
from chatterdome.kern.umgebung import rechnername


def _tokens(wert: int) -> str:
    """Grosse Zahlen kurz: 412417 wird zu 412k."""
    if wert <= 0:
        return "-"
    if wert < 10_000:
        return str(wert)
    return f"{round(wert / 1000)}k"


def _dauer(ms: int) -> str:
    """Millisekunden als Stunden und Minuten."""
    minuten = ms // 60_000
    if minuten < 60:
        return f"{minuten}m"
    return f"{minuten // 60}h {minuten % 60:02d}m"


def _groesse(pfad: Path) -> str:
    try:
        bytes_ = pfad.stat().st_size
    except OSError:
        return "-"
    if bytes_ < 1024 * 1024:
        return f"{round(bytes_ / 1024)} KB"
    return f"{bytes_ / 1024 / 1024:.1f} MB"


def _rechner_anzeige() -> str:
    """Der Rechnername, im Demo-Modus mit sichtbarem Kennzeichen."""
    name = rechnername()
    return f"{name} ({t('demo.marker')})" if umgebung.demo() else name


class KopfPanel(InfoHeader):  # type: ignore[misc]
    """Vier Spalten: Betrieb, Technik, Netz, Namen."""

    def __init__(self, bus_datei: Path, **kwargs: Any) -> None:
        self._bus_datei = bus_datei
        items = [
            # Spalte 1 - Betrieb
            InfoItem("uptime", t("head.uptime"), "-"),
            InfoItem("agents", t("head.agents"), "-"),
            InfoItem("busy", t("head.busy"), "-"),
            InfoItem("open", t("head.open"), "-"),
            # Spalte 2 - Technik
            InfoItem("claude", t("head.claude"), "-"),
            InfoItem("system", t("head.system"), "-"),
            InfoItem("node", t("head.node"), "-"),
            InfoItem("sqlite", t("head.sqlite"), sqlite3.sqlite_version),
            # Spalte 3 - Netz
            InfoItem("host", t("head.host"), _rechner_anzeige()),
            InfoItem("mesh", t("head.mesh"), "-"),
            InfoItem("reachable", t("head.reachable"), "-"),
            InfoItem("updated", t("head.updated"), "-"),
            # Spalte 4 - Konto und Namen
            InfoItem("login", t("head.login"), "-"),
            InfoItem("pool", t("head.pool"), "-"),
            InfoItem("free", t("head.free"), "-"),
            InfoItem("db", t("head.db"), str(bus_datei)),
        ]
        super().__init__(items, columns=4, fill="column", label_width=16, **kwargs)

    def on_mount(self) -> None:
        self.set_value("node", f"{sys.version_info.major}.{sys.version_info.minor} / node")

    def uebernehmen(self, bestand: Bestand, *, nur_lokal: bool, laufzeit_ms: int) -> None:
        """Traegt die Werte einer Abfrage ein."""
        self.set_value("uptime", _dauer(laufzeit_ms))
        self.set_value("agents", str(len(bestand.agenten)))
        self.set_value(
            "busy",
            str(bestand.beschaeftigt),
            value_style="bold yellow" if bestand.beschaeftigt else "",
        )
        self.set_value(
            "open",
            str(bestand.offene_auftraege),
            value_style="bold" if bestand.offene_auftraege else "",
        )
        self.set_value("mesh", t("mesh.off") if nur_lokal else t("mesh.on"))
        rechner = {a.rechner for a in bestand.agenten}
        fehlend = len(bestand.fehler)
        self.set_value(
            "reachable",
            f"{len(rechner)}" + (f" ({t('head.gone', n=fehlend)})" if fehlend else ""),
            value_style="bold red" if fehlend else "",
        )
        self.set_value("updated", format_datetime(bestand.zeit))
        self.set_value("system", bestand.system or "-")
        self.set_value("claude", _claude_version(bestand))
        self._anmeldung_setzen(bestand.anmeldung)
        self._rahmen_setzen(bestand)

    def _rahmen_setzen(self, bestand: Bestand) -> None:
        """Wartende und Abo-Grenzen stehen im Rahmen.

        Beides gibt es nur manchmal. Als Feld im Raster stuende dort sonst
        meistens ein Strich, und eine fuenfte Zeile ginge der Tabelle verloren.
        """
        teile: list[Content] = []
        wartende = len(bestand.wartende)
        if wartende:
            teile.append(Content.styled(
                f" {t('head.waiting', n=wartende)} ", "bold #1e1e1e on #f1c40f"))
        grenzen = _gueltige_grenzen(bestand.limits, time.time())
        for name, prozent, _bis in grenzen:
            teile.append(Content.styled(f"{name} {prozent:.0f} %", _grenzstil(prozent)))
        self.border_title = Content("  ·  ").join(teile) if teile else ""
        self.tooltip = _grenzhinweis(grenzen, bestand.limits) if grenzen else None

    def _anmeldung_setzen(self, iso: str) -> None:
        """Traegt ein, wann eine neue Anmeldung faellig wird.

        Gemeint ist der Refresh-Token. Der Zugriffstoken laeuft nach Stunden
        ab und wird still erneuert - ihn anzuzeigen waere ein Fehlalarm.
        """
        if not iso:
            self.set_value("login", "-")
            return
        try:
            frist = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
        except (ValueError, TypeError):
            self.set_value("login", "-")
            return
        tage = (frist - datetime.now(frist.tzinfo)).days
        stil = "bold red" if tage <= 2 else ("yellow" if tage <= 7 else "")
        self.set_value(
            "login",
            f"{frist.strftime('%d.%m.%Y')}  ({t('head.login_days', tage=max(tage, 0))})",
            value_style=stil,
        )

    def namen_setzen(self, pool: str, frei: int) -> None:
        """Traegt den Namenspool ein - kommt aus einer eigenen Abfrage."""
        self.set_value("pool", pool or "-")
        self.set_value("free", str(frei))


def _gueltige_grenzen(limits: Limits | None, jetzt: float) -> list[tuple[str, float, int]]:
    """(Name, Prozent, Ende) je Fenster, das noch laeuft.

    Ist das Ende vorbei, sagt der Wert nichts mehr: das neue Fenster beginnt bei
    null, und gemeldet wird es erst mit der naechsten Antwort. Dann steht nichts
    da statt einer alten Zahl.
    """
    if limits is None:
        return []
    fenster = (
        (t("limits.five_hours"), limits.fuenf_stunden, limits.fuenf_stunden_bis),
        (t("limits.seven_days"), limits.sieben_tage, limits.sieben_tage_bis),
    )
    return [
        (name, prozent, bis)
        for name, prozent, bis in fenster
        if prozent is not None and not 0 < bis <= jetzt
    ]


def _grenzstil(prozent: float) -> str:
    if prozent >= 95:
        return "bold #e74c3c"
    return "bold #f1c40f" if prozent >= 80 else ""


def _grenzhinweis(grenzen: list[tuple[str, float, int]], limits: Limits | None) -> Content:
    """Wann die Fenster enden und von wann die Zahlen sind, beides in Ortszeit."""
    zeilen = [t("limits.title")]
    for name, prozent, bis in grenzen:
        zeile = f"{name}: {prozent:.0f} %"
        if bis > 0:
            # astimezone() ohne Angabe ist die Zeitzone des Rechners.
            ende = datetime.fromtimestamp(bis).astimezone()
            zeile = f"{zeile}, {t('limits.resets', zeit=format_datetime(ende.isoformat()))}"
        zeilen.append(zeile)
    if limits is not None and limits.stand:
        zeilen.append(t("limits.as_of", zeit=format_datetime(limits.stand)))
    return Content("\n".join(zeilen))


def _claude_version(bestand: Bestand) -> str:
    """Haeufigste Claude-Version im Bestand, mit Hinweis auf Abweichungen.

    Frisch gestartete Sitzungen haben noch keinen Transkript-Eintrag und
    damit keine Version - die zaehlen hier nicht mit, statt eine Luecke zu
    erfinden.
    """
    versionen = Counter(a.version for a in bestand.agenten if a.version)
    if not versionen:
        # Keine Sitzung hat bisher geantwortet - dann gilt die installierte
        # Fassung des Rechners, die der Operator dafuer nachschlaegt.
        return bestand.claude_version or "-"
    (haeufigste, _), *rest = versionen.most_common()
    return f"{haeufigste} (+{len(rest)})" if rest else str(haeufigste)
