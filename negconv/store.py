"""Centrale opslag van bewerkingen (geen Qt): één SQLite-bestand in de programmamap.

Bewust géén bestanden naast de foto's (gebruiker wil de fotomappen schoon houden).
- Programmamap: map van de .exe, of de projectmap bij starten vanuit de broncode.
  Niet schrijfbaar (bv. Program Files) -> %APPDATA%\\NegativeConverter.
- Eén rij per bewerkte foto: sleutel = volledig pad; daarnaast naam + bestandsgrootte, zodat
  een foto na het verplaatsen/hernoemen van de map toch wordt teruggevonden.
- Oude opslagbestanden naast de foto (<foto>.negconv.json, eerdere versie) worden bij het
  openen overgenomen en daarna weggehaald.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time

from . import sidecar
from .processing import EditSettings

DB_NAME = "bewerkingen.db"


def _writable(d: str) -> bool:
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".schrijftest")
        with open(probe, "w"):
            pass
        os.remove(probe)
        return True
    except OSError:
        return False


def data_dir() -> str:
    """Map voor bewerkingen en templates: de programmamap (zie boven)."""
    override = os.environ.get("NEGCONV_DATA_DIR")  # voor tests
    if override:
        return override
    if getattr(sys, "frozen", False):
        d = os.path.dirname(sys.executable)
    else:
        d = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _writable(d):
        return d
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "NegativeConverter")


def _key(photo: str) -> str:
    return os.path.normcase(os.path.abspath(photo))


def _size(photo: str) -> int:
    try:
        return os.path.getsize(photo)
    except OSError:
        return -1


class EditStore:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(data_dir(), DB_NAME)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=5)
        self.db.execute("""CREATE TABLE IF NOT EXISTS edits (
            key TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL,
            settings TEXT NOT NULL, updated REAL NOT NULL)""")
        self.db.execute("CREATE INDEX IF NOT EXISTS by_name_size ON edits (name, size)")
        self.db.commit()

    def close(self):
        self.db.close()

    def load(self, photo: str) -> EditSettings | None:
        """Opgeslagen bewerkingen van een foto, of None."""
        row = self.db.execute("SELECT settings FROM edits WHERE key = ?", (_key(photo),)).fetchone()
        if row is None:
            # map verplaatst/hernoemd: zelfde bestandsnaam en grootte (alleen als eenduidig)
            rows = self.db.execute("SELECT key, settings FROM edits WHERE name = ? AND size = ?",
                                   (os.path.basename(photo).lower(), _size(photo))).fetchall()
            if len(rows) == 1:
                self._rekey(rows[0][0], photo)
                row = (rows[0][1],)
        if row is not None:
            self._remove_legacy(photo)
            try:
                return sidecar.from_dict(json.loads(row[0]))
            except (ValueError, TypeError, AttributeError):
                return None
        return self._migrate_legacy(photo)

    def save(self, photo: str, s: EditSettings):
        """Bewaren als er iets bewerkt is, anders de rij weghalen."""
        if not sidecar.is_edited(s):
            self.db.execute("DELETE FROM edits WHERE key = ?", (_key(photo),))
        else:
            self.db.execute(
                "INSERT INTO edits (key, name, size, settings, updated) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET name = excluded.name, size = excluded.size, "
                "settings = excluded.settings, updated = excluded.updated",
                (_key(photo), os.path.basename(photo).lower(), _size(photo),
                 json.dumps(sidecar.to_dict(s)), time.time()))
        self.db.commit()

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM edits").fetchone()[0]

    def _rekey(self, old_key: str, photo: str):
        self.db.execute("UPDATE edits SET key = ? WHERE key = ?", (_key(photo), old_key))
        self.db.commit()

    def _migrate_legacy(self, photo: str) -> EditSettings | None:
        """Oud opslagbestand naast de foto overnemen en daarna weghalen."""
        legacy = sidecar.sidecar_path(photo)
        if not os.path.isfile(legacy):
            return None
        s = sidecar.load(photo)
        if s is not None:
            self.save(photo, s)
        self._remove_legacy(photo)
        return s

    @staticmethod
    def _remove_legacy(photo: str):
        try:
            os.remove(sidecar.sidecar_path(photo))
        except OSError:
            pass  # bestaat niet, of alleen-lezen map: volgende keer opnieuw
