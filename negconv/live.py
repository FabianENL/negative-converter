"""Live mode: nieuwe foto's in een map herkennen (zonder Qt, los te testen).

De camera-software schrijft bestanden in stukjes weg; een foto telt pas als het bestand
een tijdje niet meer verandert en te openen is. Komen er een RAW en een JPG met dezelfde
naam binnen (camera op RAW+JPG), dan wordt alleen de RAW gebruikt.
"""
from __future__ import annotations

import errno
import os
import re
import shutil
from datetime import date

from .imageio import is_raw, is_supported

STABLE_S = 1.0       # bestand moet zo lang onveranderd zijn voordat het geladen wordt
JPG_GRACE_S = 4.0    # zo lang wachten of er bij een JPG nog een RAW met dezelfde naam komt
TRASH_DIR = "prullenbak"
SCANS_DIR = "scans"      # filmrol: hierheen worden nieuwe foto's verplaatst
EXPORT_DIR = "export"    # filmrol: standaard exportmap

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def roll_name(day: date, film: str = "", expired: bool = False, text: str = "") -> str:
    """Naam van een filmrol: '<dd-mm-jjjj> <film> <verlopen> <tekst>', lege delen weggelaten.
    Tekens die Windows niet toestaat in een mapnaam worden weggehaald."""
    parts = [day.strftime("%d-%m-%Y"), film.strip(), "verlopen" if expired else "", text.strip()]
    return clean_name(" ".join(p for p in parts if p))


def clean_name(name: str) -> str:
    """Bruikbare mapnaam: verboden tekens weg, geen punt/spatie aan het eind (Windows)."""
    name = _BAD_CHARS.sub("", name)
    return re.sub(r"\s+", " ", name).strip().rstrip(". ")


class Roll:
    """Een filmrol: <locatie>/<naam>/ met de submappen scans/ en export/."""

    def __init__(self, root: str):
        self.root = os.path.normpath(root)
        self.name = os.path.basename(self.root)
        self.scans = os.path.join(self.root, SCANS_DIR)
        self.export = os.path.join(self.root, EXPORT_DIR)

    @classmethod
    def from_folder(cls, folder: str) -> "Roll":
        """Rol bij een gekozen map; wie de map 'scans' of 'export' zelf kiest, krijgt de rol
        erboven."""
        folder = os.path.normpath(folder)
        if not os.path.isdir(os.path.join(folder, SCANS_DIR)) \
                and os.path.basename(folder).lower() in (SCANS_DIR, EXPORT_DIR):
            return cls(os.path.dirname(folder))
        return cls(folder)

    def exists(self) -> bool:
        return os.path.isdir(self.scans)

    def create(self):
        os.makedirs(self.scans, exist_ok=True)
        os.makedirs(self.export, exist_ok=True)

    def photos(self) -> list[str]:
        """Foto's in scans/ op naam; bij RAW+JPG met dezelfde naam alleen de RAW."""
        try:
            names = [n for n in os.listdir(self.scans)
                     if is_supported(n) and os.path.isfile(os.path.join(self.scans, n))]
        except OSError:
            return []
        raw_stems = {_stem(n) for n in names if is_raw(n)}
        keep = [n for n in names if is_raw(n) or _stem(n) not in raw_stems]
        return [os.path.join(self.scans, n) for n in sorted(keep, key=str.lower)]


def move_into(path: str, folder: str) -> str:
    """Bestand naar een map verplaatsen (ook naar een andere schijf); bestaat de naam al,
    dan 'X (2).ARW'. Geeft het nieuwe pad terug."""
    target = _free_name(os.path.join(folder, os.path.basename(path)))
    try:
        os.rename(path, target)  # zelfde schijf: direct
    except OSError as e:
        if e.errno != errno.EXDEV and getattr(e, "winerror", None) != 17:
            raise  # bv. bestand op slot: niets veranderd, later opnieuw
        shutil.copy2(path, target)  # andere schijf: kopiëren en dan het origineel wissen
        try:
            os.remove(path)
        except OSError:
            try:  # origineel nog in gebruik: kopie weer weg, zodat er geen dubbele ontstaat
                os.remove(target)
            except OSError:
                pass
            raise
    return os.path.normpath(target)


def _free_name(target: str) -> str:
    """'X.ARW' bestaat al → 'X (2).ARW', 'X (3).ARW', …"""
    if not os.path.exists(target):
        return target
    base, ext = os.path.splitext(target)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


def move_to_trash(path: str, folder: str) -> list[tuple[str, str]]:
    """'Verwijderen' in live mode: niet wissen maar verplaatsen naar <map>/prullenbak.

    Bestanden met dezelfde naam (de JPG bij een RAW) gaan mee.
    Geeft (oud pad, pad in prullenbak) per bestand terug — nodig om terug te zetten.
    """
    trash = os.path.join(folder, TRASH_DIR)
    os.makedirs(trash, exist_ok=True)
    stem, src_dir = _stem(path), os.path.dirname(path)
    siblings = [os.path.join(src_dir, n) for n in sorted(os.listdir(src_dir))
                if is_supported(n) and _stem(n) == stem
                and os.path.normcase(os.path.join(src_dir, n)) != os.path.normcase(path)]
    moved = []
    for f in [path] + siblings:
        if os.path.isfile(f):
            target = _free_name(os.path.join(trash, os.path.basename(f)))
            os.replace(f, target)  # zelfde schijf: direct, geen kopie
            moved.append((f, target))
    return moved


def restore_from_trash(moved: list[tuple[str, str]]):
    """Verwijderen ongedaan maken: bestanden terug naar hun oude plek.

    Staat er inmiddels een ander bestand op die plek, dan wordt niets overschreven (OSError).
    """
    for orig, target in moved:
        if os.path.exists(orig):
            raise FileExistsError(f"{os.path.basename(orig)} bestaat al weer in de map")
    for orig, target in moved:
        os.replace(target, orig)


def _stem(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0].lower()


def _ext(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def _readable(path: str) -> bool:
    """Op Windows is een bestand dat nog geschreven wordt vaak niet te openen."""
    try:
        with open(path, "rb") as f:
            f.read(1)
        return True
    except OSError:
        return False


class LiveFolder:
    """Houdt één map bij (niet de submappen, dus de exportmap 'positief' telt niet mee).

    scan(now) geeft een lijst gebeurtenissen:
      ("add", pad)              nieuwe foto voor de wachtrij
      ("replace", oud, nieuw)   RAW kwam later binnen dan de JPG met dezelfde naam

    Met move_to (filmrol) wordt elke nieuwe foto eerst naar die map verplaatst; de paden in
    de gebeurtenissen zijn dan de nieuwe paden. Een JPG die naast een RAW binnenkomt gaat
    ook mee (wordt verder genegeerd). Lukt verplaatsen (nog) niet, dan volgende scan opnieuw.
    """

    def __init__(self, folder: str, stable_s: float = STABLE_S, jpg_grace_s: float = JPG_GRACE_S):
        self.folder = os.path.normpath(folder)
        self.stable_s, self.jpg_grace_s = stable_s, jpg_grace_s
        self._done: set[str] = set(self._list())   # wat er al stond telt niet als nieuw
        self._ignored: set[str] = set()            # door de app zelf geschreven (export)
        self._pending: dict[str, list] = {}        # pad -> [(grootte, mtime), stabiel sinds, eerst gezien]
        self._emitted: dict[str, str] = {}         # naam zonder extensie -> pad in de wachtrij
        self.move_to: str | None = None            # filmrol: map 'scans'

    def _list(self) -> list[str]:
        try:
            with os.scandir(self.folder) as it:
                return sorted(os.path.normpath(e.path) for e in it
                              if e.is_file() and is_supported(e.name))
        except OSError:  # map (tijdelijk) weg of niet bereikbaar
            return []

    def ignore(self, paths):
        """Bestanden die de app zelf schrijft (export in dezelfde map) niet oppikken."""
        for p in paths:
            self._ignored.add(os.path.normcase(os.path.normpath(p)))

    def scan(self, now: float) -> list[tuple]:
        files = self._list()
        present = set(files)
        for p in list(self._pending):
            if p not in present:  # weer verdwenen (bv. tijdelijk bestand)
                del self._pending[p]

        for p in files:
            if p in self._done or os.path.normcase(p) in self._ignored:
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            sig = (st.st_size, st.st_mtime_ns)
            ent = self._pending.get(p)
            if ent is None:
                self._pending[p] = [sig, now, now]
            elif ent[0] != sig:  # nog aan het schrijven
                ent[0], ent[1] = sig, now

        ready = [p for p, (sig, since, _) in sorted(self._pending.items())
                 if sig[0] > 0 and now - since >= self.stable_s and _readable(p)]
        events = []
        for p in [p for p in ready if is_raw(p)]:
            stem = _stem(p)
            old = self._emitted.get(stem)
            new = self._finish(p)
            if new is None:
                continue
            if old is None:
                self._emitted[stem] = new
                events.append(("add", new))
            elif not is_raw(old):
                self._emitted[stem] = new
                events.append(("replace", old, new))
            elif self.move_to and _ext(old) == _ext(p):
                # filmrol: de vorige is al weg uit de live-map, dus zelfde naam = nieuwe foto
                # (bv. teller van de camera opnieuw begonnen)
                self._emitted[stem] = new
                events.append(("add", new))
            # tweede RAW met dezelfde naam (bv. .ARW en .DNG): negeren
        for p in [p for p in ready if not is_raw(p)]:
            stem = _stem(p)
            old = self._emitted.get(stem)
            if old is not None and not (self.move_to and _ext(old) == _ext(p)):
                self._finish(p)            # RAW is er al: JPG negeren (wel mee verplaatsen)
                continue
            if any(is_raw(q) and _stem(q) == stem for q in self._pending):
                continue                   # RAW met dezelfde naam wordt nog geschreven
            if now - self._pending[p][2] < self.jpg_grace_s:
                continue                   # even wachten of er nog een RAW komt
            new = self._finish(p)
            if new is None:
                continue
            self._emitted[stem] = new
            events.append(("add", new))
        return events

    def _finish(self, p: str) -> str | None:
        """Klaar met dit bestand; met move_to eerst verplaatsen. None = lukte niet (nog)."""
        new = p
        if self.move_to and os.path.normcase(os.path.normpath(self.move_to)) \
                != os.path.normcase(self.folder):  # zelfde map: niet eindeloos verplaatsen
            try:
                os.makedirs(self.move_to, exist_ok=True)
                new = move_into(p, self.move_to)
            except OSError:  # bv. nog op slot bij de camera-software: volgende scan opnieuw
                return None
            # bestand is weg uit de live-map: komt er later weer een met deze naam, dan is
            # dat een nieuwe foto (dus niet in _done)
        else:
            self._done.add(p)
        self._pending.pop(p, None)
        return new
