"""Tests voor het bewaren van bewerkingen (negconv/sidecar.py). Geen scans nodig."""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from negconv import sidecar  # noqa: E402
from negconv.live import move_to_trash, restore_from_trash  # noqa: E402
from negconv.processing import EditSettings  # noqa: E402


def _tmp_photo(name="DSC00001.ARW"):
    d = tempfile.mkdtemp(prefix="sidecar_")
    p = os.path.join(d, name)
    with open(p, "wb") as f:
        f.write(b"raw")
    return d, p


def test_roundtrip_all_fields():
    d, p = _tmp_photo()
    s = EditSettings(rotation=2, crop=(0.1, 0.2, 0.9, 0.8), crop_manual=True,
                     film_base=(0.3, 0.1, 0.04), base_source="picked", exposure=0.33,
                     cc_m=3, cc_b=-2, temperature=-0.25, clarity=0.4,
                     curve_r=((0.0, 0.0), (0.4, 0.5), (1.0, 1.0)))
    sidecar.save(p, s)
    back = sidecar.load(p)
    assert back == s, (back, s)
    assert isinstance(back.curve_r[1], tuple) and isinstance(back.crop, tuple)
    shutil.rmtree(d)


def test_only_edited_photos_get_a_file():
    d, p = _tmp_photo()
    s = EditSettings(crop=(0.1, 0.1, 0.9, 0.9), film_base=(0.3, 0.1, 0.04))  # alleen auto
    sidecar.save(p, s)
    assert not os.path.exists(sidecar.sidecar_path(p))
    s.cc_y = 1
    sidecar.save(p, s)
    assert os.path.exists(sidecar.sidecar_path(p))
    s.cc_y = 0  # alles terug naar standaard: bestand weer weg
    sidecar.save(p, s)
    assert not os.path.exists(sidecar.sidecar_path(p))
    for kw in ({"crop_manual": True}, {"base_source": "picked"}, {"base_source": "copied"},
               {"rotation": 2}):
        t = EditSettings(crop=(0.1, 0.1, 0.9, 0.9), film_base=(0.3, 0.1, 0.04), **kw)
        assert sidecar.is_edited(t), kw
    shutil.rmtree(d)


def test_unknown_missing_and_broken_values():
    d, p = _tmp_photo()
    data = {"version": 99, "settings": {"exposure": 0.5, "nieuw_in_later_versie": 1,
                                        "cc_m": "kapot", "crop": [0.1, 0.2]}}
    with open(sidecar.sidecar_path(p), "w", encoding="utf-8") as f:
        json.dump(data, f)
    s = sidecar.load(p)
    assert s.exposure == 0.5 and s.cc_m == 0 and s.crop is None
    with open(sidecar.sidecar_path(p), "w", encoding="utf-8") as f:
        f.write("{ half geschreven")
    assert sidecar.load(p) is None
    shutil.rmtree(d)


def test_trash_moves_sidecar_and_restores():
    d, p = _tmp_photo()
    sidecar.save(p, EditSettings(cc_c=2))
    moved = move_to_trash(p, d)
    assert not os.path.exists(sidecar.sidecar_path(p))
    assert os.path.exists(os.path.join(d, "prullenbak", os.path.basename(sidecar.sidecar_path(p))))
    restore_from_trash(moved)
    assert sidecar.load(p).cc_c == 2
    shutil.rmtree(d)


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("OK  ", name)
            except AssertionError as e:
                failed += 1
                print("FAIL", name, e)
    sys.exit(1 if failed else 0)
