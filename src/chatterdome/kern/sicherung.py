"""Liegt das Gedaechtnis nur auf diesem Rechner?

Claude Code legt seine Notizen im Benutzerordner ab. Geht die Platte kaputt, sind
sie weg, und kein anderer Rechner kennt sie. Als gesichert gilt ein Ordner, wenn
sein Inhalt schon einmal zu einem Git-Remote gepusht wurde oder wenn er in einem
Cloud-Ordner oder auf einem Netzlaufwerk liegt.

Andere Wege, etwa ein Backup des ganzen Rechners, sind von hier nicht zu sehen.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from chatterdome.kern import umgebung
from chatterdome.kern.gedaechtnis import INDEX_NAME

ZEITGRENZE_S = 10

_CLOUD = re.compile(
    r"^(dropbox|onedrive|google ?drive|googledrive|my drive|meine ablage"
    r"|icloud ?drive|mobile documents|nextcloud|owncloud)(\b|$)",
    re.IGNORECASE,
)
"""Ordnernamen der gaengigen Abgleichdienste, auch "OneDrive - Firma"."""

_NETZLAUFWERK = 4
"""``DRIVE_REMOTE`` von GetDriveTypeW."""


MOUNTS = Path("/proc/mounts")
_NETZ_DATEISYSTEME = frozenset({"nfs", "nfs4", "cifs", "smb3", "fuse.sshfs", "fuse.rclone"})


@dataclass(frozen=True, slots=True)
class Ungesichert:
    """Ein Ordner mit Notizen, die es nur hier gibt."""

    name: str
    pfad: Path
    notizen: int


def _in_der_cloud(pfad: Path) -> bool:
    return any(_CLOUD.match(teil) for teil in pfad.parts)


def _netz_mount(pfad: str, zeilen: Iterable[str]) -> bool:
    """Ob das Dateisystem unter dem Pfad im Netz liegt, der laengste Einhaengepunkt zaehlt."""
    laenge, art = -1, ""
    for zeile in zeilen:
        teile = zeile.split()
        if len(teile) < 3:
            continue
        punkt = teile[1].replace("\\040", " ").rstrip("/")
        if len(punkt) > laenge and (pfad == punkt or pfad.startswith(f"{punkt}/")):
            laenge, art = len(punkt), teile[2]
    return art in _NETZ_DATEISYSTEME


def _im_netz(pfad: Path) -> bool:
    if sys.platform != "win32":
        try:
            zeilen = MOUNTS.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return False
        return _netz_mount(pfad.as_posix(), zeilen)
    if pfad.drive.startswith("\\\\"):
        return True
    return bool(ctypes.windll.kernel32.GetDriveTypeW(f"{pfad.drive}\\") == _NETZLAUFWERK)


def _im_repo(pfad: Path) -> bool:
    return any((ordner / ".git").exists() for ordner in (pfad, *pfad.parents))


def _gepusht(pfad: Path) -> bool | None:
    """Ob der Inhalt des Ordners je bei einem Remote ankam, None wenn unklar.

    Ein Repo allein genuegt nicht: ohne Remote, vor dem ersten Push oder mit dem
    Ordner in der .gitignore liegt trotzdem alles nur hier.
    """
    if not _im_repo(pfad):
        return False
    try:
        lauf = subprocess.run(  # fester Befehl, keine Shell
            ["git", "-C", str(pfad), "rev-list", "-1", "--remotes", "--", "."],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            creationflags=umgebung.EIGENE_KONSOLE,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
            timeout=ZEITGRENZE_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return bool(lauf.stdout.strip()) if lauf.returncode == 0 else None


def _mehr_als_ein_index(index: Path) -> bool:
    """Ob in der MEMORY.md eigene Notizen stehen und nicht nur Verweise."""
    if not index.is_file():
        return False
    zeilen = index.read_text(encoding="utf-8", errors="replace").splitlines()
    return any(
        z.strip() and not z.lstrip().startswith(("#", "---")) and "](" not in z for z in zeilen)


def nur_lokal(orte: Iterable[tuple[str, Path]]) -> list[Ungesichert]:
    """Die Ordner, deren Notizen es nur auf diesem Rechner gibt, der groesste zuerst.

    Was sich nicht klaeren laesst, fehlt in der Liste: gewarnt wird nur vor dem,
    was feststeht.
    """
    treffer = []
    for name, pfad in orte:
        try:
            # Aufgeloest: ~/.claude/memory ist oft ein Link in ein Repo.
            ziel = pfad.resolve()
            anzahl = sum(1 for d in ziel.glob("*.md") if d.name != INDEX_NAME)
            if not anzahl and _mehr_als_ein_index(ziel / INDEX_NAME):
                anzahl = 1
            if not anzahl or _in_der_cloud(ziel) or _im_netz(ziel):
                continue
            if _gepusht(ziel) is False:
                treffer.append(Ungesichert(name, pfad, anzahl))
        except OSError:
            continue
    return sorted(treffer, key=lambda u: -u.notizen)
