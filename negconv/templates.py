"""Templates: bewerkingen bewaren om op andere foto's toe te passen (geen Qt).

Een template bevat alle instellingen behalve wat per frame verschilt: de filmbasis en de
uitsnede (die wordt per foto automatisch bepaald). Draaien en spiegelen gaan wél mee (meestal
voor de hele rol gelijk). Opslag: templates.json in de programmamap (naast bewerkingen.db, zie store.data_dir).
Een eerdere versie bewaarde ze in %APPDATA%\\NegativeConverter; dat bestand wordt eenmalig
overgenomen.
"""
from __future__ import annotations

import json
import os
from dataclasses import fields

from . import processing as proc
from .sidecar import from_dict, to_dict
from .store import data_dir

VERSION = 1
EXCLUDED = {"crop", "crop_manual", "film_base", "base_source"}
TEMPLATE_FIELDS = [f.name for f in fields(proc.EditSettings) if f.name not in EXCLUDED]


def _old_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "NegativeConverter", "templates.json")


def default_path() -> str:
    return os.path.join(data_dir(), "templates.json")


class TemplateStore:
    """Templates op naam, direct weggeschreven bij elke wijziging."""

    def __init__(self, path: str | None = None):
        self.path = path or default_path()
        self._items: dict[str, dict] = {}
        old = _old_path()
        if path is None and not os.path.exists(self.path) and os.path.isfile(old) \
                and os.path.normcase(old) != os.path.normcase(self.path):
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(old, "rb") as src, open(self.path, "wb") as dst:  # eenmalig overnemen
                dst.write(src.read())
        self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            items = data.get("templates", {})
            if isinstance(items, dict):
                self._items = {str(k): v for k, v in items.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            self._items = {}

    def _write(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"app": "Negative Converter", "version": VERSION,
                       "templates": self._items}, f, indent=1)
        os.replace(tmp, self.path)

    def names(self) -> list[str]:
        return sorted(self._items, key=str.lower)

    def get(self, name: str) -> dict | None:
        """De instellingen van een template (alleen TEMPLATE_FIELDS), of None."""
        d = self._items.get(name)
        if d is None:
            return None
        s = from_dict(d)  # zelfde controle op kapotte/onbekende waarden als opslagbestanden
        return {k: getattr(s, k) for k in TEMPLATE_FIELDS if k in d}

    def save(self, name: str, s: proc.EditSettings):
        d = to_dict(s)
        self._items[name] = {k: d[k] for k in TEMPLATE_FIELDS}
        self._write()

    def delete(self, name: str):
        if self._items.pop(name, None) is not None:
            self._write()


def apply_template(s: proc.EditSettings, values: dict):
    """Template toepassen op een foto (in place). Filmbasis en uitsnede blijven; verandert
    de draaiing/spiegeling, dan draait/spiegelt de uitsnede mee (zelfde stukje film)."""
    old_rot, old_flip = s.rotation, s.flip
    for k, v in values.items():
        if k in TEMPLATE_FIELDS:
            setattr(s, k, v)
    if s.crop is not None and (s.rotation % 4, s.flip) != (old_rot % 4, old_flip):
        s.crop = proc.reorient_crop(s.crop, old_rot, old_flip, s.rotation, s.flip)
