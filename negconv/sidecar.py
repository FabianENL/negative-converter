"""Bewerkingen bewaren tussen sessies: een klein JSON-bestand naast de foto.

DSC08570.ARW -> DSC08570.ARW.negconv.json (volledige naam, zodat een RAW en JPG met
dezelfde naam elk hun eigen bestand hebben). De foto zelf wordt nooit aangeraakt.
Alleen foto's die echt bewerkt zijn krijgen een bestand; alleen bekijken niet (dan zijn
uitsnede en filmbasis automatisch bepaald en worden ze de volgende keer opnieuw bepaald).
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, fields

from .processing import EditSettings

SUFFIX = ".negconv.json"
VERSION = 1
# automatisch bepaald (tellen niet als bewerking, tenzij zelf gekozen; zie is_edited)
_AUTO_FIELDS = {"crop", "film_base", "base_source", "crop_manual"}


def sidecar_path(photo_path: str) -> str:
    return photo_path + SUFFIX


def to_dict(s: EditSettings) -> dict:
    d = asdict(s)
    for k, v in d.items():  # tuples -> lijsten (zoals JSON ze teruggeeft), vergelijkbaar
        if isinstance(v, tuple):
            d[k] = [list(x) if isinstance(x, tuple) else x for x in v]
    return d


_DEFAULT = to_dict(EditSettings())


def is_edited(s: EditSettings) -> bool:
    """Is er iets dat de gebruiker zelf gekozen heeft?"""
    d = to_dict(s)
    if any(d[k] != v for k, v in _DEFAULT.items() if k not in _AUTO_FIELDS):
        return True
    return s.crop_manual or (s.base_source != "auto" and s.film_base is not None)


def from_dict(d: dict) -> EditSettings:
    """Onbekende sleutels negeren, ontbrekende = standaard (oudere/nieuwere versies)."""
    s = EditSettings()
    for f in fields(EditSettings):
        if f.name not in d:
            continue
        v, default = d[f.name], getattr(s, f.name)
        try:
            if f.name in ("crop", "film_base"):
                v = None if v is None else tuple(float(x) for x in v)
                if v is not None and len(v) != (4 if f.name == "crop" else 3):
                    continue
            elif f.name.startswith("curve_"):
                v = tuple((float(a), float(b)) for a, b in v)
                if len(v) < 2:
                    continue
            elif isinstance(default, bool):
                v = bool(v)
            elif isinstance(default, int):
                v = int(v)
            elif isinstance(default, float):
                v = float(v)
            elif isinstance(default, str):
                v = str(v)
        except (TypeError, ValueError):
            continue  # kapotte waarde: standaard houden
        setattr(s, f.name, v)
    return s


def load(photo_path: str) -> EditSettings | None:
    """Opgeslagen bewerkingen, of None als er niets (bruikbaars) is."""
    try:
        with open(sidecar_path(photo_path), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("settings"), dict):
        return None
    return from_dict(d["settings"])


def save(photo_path: str, s: EditSettings) -> None:
    """Schrijven als er iets bewerkt is, anders een oud bestand weghalen. OSError bij
    een map waarin niet geschreven kan worden."""
    path = sidecar_path(photo_path)
    if not is_edited(s):
        if os.path.exists(path):
            os.remove(path)
        return
    data = {"app": "Negative Converter", "version": VERSION,
            "photo": os.path.basename(photo_path), "settings": to_dict(s)}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)  # in één keer: nooit een half geschreven bestand
