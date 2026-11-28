"""Live mode: nieuwe foto's in een map herkennen (zonder Qt, los te testen).

De camera-software schrijft bestanden in stukjes weg; een foto telt pas als het bestand
een tijdje niet meer verandert en te openen is. Komen er een RAW en een JPG met dezelfde
naam binnen (camera op RAW+JPG), dan wordt alleen de RAW gebruikt.
"""
from __future__ import annotations

import os

from .imageio import is_raw, is_supported
from .sidecar import sidecar_path

STABLE_S = 1.0       # bestand moet zo lang onveranderd zijn voordat het geladen wordt
JPG_GRACE_S = 4.0    # zo lang wachten of er bij een JPG nog een RAW met dezelfde naam komt
TRASH_DIR = "prullenbak"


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
            side = sidecar_path(f)  # opgeslagen bewerkingen gaan mee
            if os.path.isfile(side):
                side_target = _free_name(sidecar_path(target))
                os.replace(side, side_target)
                moved.append((side, side_target))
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
    """

    def __init__(self, folder: str, stable_s: float = STABLE_S, jpg_grace_s: float = JPG_GRACE_S):
        self.folder = os.path.normpath(folder)
        self.stable_s, self.jpg_grace_s = stable_s, jpg_grace_s
        self._done: set[str] = set(self._list())   # wat er al stond telt niet als nieuw
        self._ignored: set[str] = set()            # door de app zelf geschreven (export)
        self._pending: dict[str, list] = {}        # pad -> [(grootte, mtime), stabiel sinds, eerst gezien]
        self._emitted: dict[str, str] = {}         # naam zonder extensie -> pad in de wachtrij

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
            self._finish(p)
            stem = _stem(p)
            old = self._emitted.get(stem)
            if old is None:
                self._emitted[stem] = p
                events.append(("add", p))
            elif not is_raw(old):
                self._emitted[stem] = p
                events.append(("replace", old, p))
            # tweede RAW met dezelfde naam (bv. .ARW en .DNG): negeren
        for p in [p for p in ready if not is_raw(p)]:
            stem = _stem(p)
            if stem in self._emitted:      # RAW is er al: JPG negeren
                self._finish(p)
                continue
            if any(is_raw(q) and _stem(q) == stem for q in self._pending):
                continue                   # RAW met dezelfde naam wordt nog geschreven
            if now - self._pending[p][2] < self.jpg_grace_s:
                continue                   # even wachten of er nog een RAW komt
            self._finish(p)
            self._emitted[stem] = p
            events.append(("add", p))
        return events

    def _finish(self, p: str):
        self._done.add(p)
        self._pending.pop(p, None)
