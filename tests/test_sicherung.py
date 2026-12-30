"""Ob Notizen nur auf diesem Rechner liegen, mit echtem git geprueft."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from chatterdome.kern import sicherung
from chatterdome.kern.gedaechtnis import gedaechtnis_orte
from chatterdome.kern.sicherung import nur_lokal


def _git(ordner: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(ordner), "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", *args],
        check=True, capture_output=True, stdin=subprocess.DEVNULL)


def _notizen(ordner: Path, anzahl: int = 2) -> Path:
    ordner.mkdir(parents=True, exist_ok=True)
    (ordner / "MEMORY.md").write_text("# Index\n", encoding="utf-8")
    for i in range(anzahl):
        (ordner / f"n{i}.md").write_text("x", encoding="utf-8")
    return ordner


def _namen(*orte: Path) -> list[str]:
    return [u.name for u in nur_lokal((p.name, p) for p in orte)]


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    fern = tmp_path / "fern.git"
    fern.mkdir()
    _git(fern, "init", "-q", "--bare")
    repo = tmp_path / "repo"
    ordner = _notizen(repo / "memory")
    _git(repo, "init", "-q", "-b", "main")
    return repo, ordner


def test_ohne_git_nur_lokal_und_der_groesste_zuerst(tmp_path: Path) -> None:
    treffer = nur_lokal([
        ("klein", _notizen(tmp_path / "a", 1)), ("gross", _notizen(tmp_path / "b", 3))])
    assert [(u.name, u.notizen) for u in treffer] == [("gross", 3), ("klein", 1)]


def test_leerer_oder_fehlender_ordner_zaehlt_nicht(tmp_path: Path) -> None:
    assert _namen(_notizen(tmp_path / "nur-index", 0), tmp_path / "fehlt") == []


def test_erst_der_push_sichert(tmp_path: Path) -> None:
    repo, ordner = _repo(tmp_path)
    assert _namen(ordner) == ["memory"], "nicht eingecheckt"
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "x")
    assert _namen(ordner) == ["memory"], "ohne Remote"
    _git(repo, "remote", "add", "origin", str(tmp_path / "fern.git"))
    assert _namen(ordner) == ["memory"], "nie gepusht"
    _git(repo, "push", "-q", "origin", "main")
    assert _namen(ordner) == []


def test_im_gepushten_repo_aber_ignoriert(tmp_path: Path) -> None:
    repo, ordner = _repo(tmp_path)
    (repo / ".gitignore").write_text("memory/\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "x")
    _git(repo, "remote", "add", "origin", str(tmp_path / "fern.git"))
    _git(repo, "push", "-q", "origin", "main")
    assert _namen(ordner) == ["memory"]


def test_unklar_ist_keine_warnung(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, ordner = _repo(tmp_path)

    def fehlt(*args: object, **kwargs: object) -> None:
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", fehlt)
    assert _namen(ordner) == []
    assert _namen(_notizen(tmp_path / "ohne-repo")) == ["ohne-repo"], "dafuer braucht es kein git"


@pytest.mark.parametrize(("teil", "sicher"), [
    ("Dropbox", True), ("Dropbox (Firma)", True), ("OneDrive - Firma", True), ("OneDrive", True),
    ("Google Drive", True), ("Meine Ablage", True), ("Nextcloud", True),
    ("dropboxer", False), ("mein-onedrive-klon", False),
])
def test_cloud_ordner(tmp_path: Path, teil: str, sicher: bool) -> None:
    assert (_namen(_notizen(tmp_path / teil / "memory")) == []) is sicher


@pytest.mark.parametrize(("pfad", "netz"), [
    ("/home/x/memory", False), ("/mnt/nas/memory", True), ("/mnt/nas2/memory", False),
    ("/mnt/mein share/memory", True), ("/mnt/nas/lokal/memory", False),
])
def test_eingehaengte_netzlaufwerke(pfad: str, netz: bool) -> None:
    zeilen = ["/dev/sda1 / ext4 rw 0 0", "nas:/v /mnt/nas nfs4 rw 0 0", "kaputt",
              "//nas/s /mnt/mein\\040share cifs rw 0 0", "/dev/sdb1 /mnt/nas/lokal ext4 rw 0 0"]
    assert sicherung._netz_mount(pfad, zeilen) is netz


def test_netzlaufwerk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ordner = _notizen(tmp_path / "memory")
    monkeypatch.setattr(sicherung, "_im_netz", lambda pfad: True)
    assert _namen(ordner) == []


def test_projektordner_ohne_index_zaehlt_mit(tmp_path: Path) -> None:
    ordner = _notizen(tmp_path / "projects" / "p" / "memory")
    (ordner / "MEMORY.md").unlink()
    (tmp_path / "projects" / "leer" / "memory").mkdir(parents=True)
    orte = gedaechtnis_orte(claude=tmp_path)
    assert [o.name for o in orte] == ["memory", "p"]
    assert [(u.name, u.notizen) for u in nur_lokal((o.name, o.pfad) for o in orte)] == [("p", 2)]


@pytest.mark.parametrize(("inhalt", "zaehlt"), [
    ("# Titel\n\n- [A](a.md) - Verweis\n---\n", False),
    ("# Titel\n\n- **Musik**: liegt auf D\n", True),
    ("", False),
])
def test_eine_memory_datei_mit_eigenen_notizen_zaehlt(
    tmp_path: Path, inhalt: str, zaehlt: bool
) -> None:
    ordner = tmp_path / "memory"
    ordner.mkdir()
    (ordner / "MEMORY.md").write_text(inhalt, encoding="utf-8")
    assert [u.notizen for u in nur_lokal([("memory", ordner)])] == ([1] if zaehlt else [])
