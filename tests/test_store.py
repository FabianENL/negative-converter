"""Tests voor het bewaren van bewerkingen (negconv/store.py, één database). Geen scans nodig."""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from negconv import sidecar  # noqa: E402
from negconv.live import move_to_trash, restore_from_trash  # noqa: E402
from negconv.processing import EditSettings  # noqa: E402
from negconv.store import EditStore, data_dir  # noqa: E402


def _setup(name="DSC00001.ARW", content=b"raw-bytes"):
    d = tempfile.mkdtemp(prefix="store_")
    photos = os.path.join(d, "fotos")
    os.makedirs(photos)
    p = os.path.join(photos, name)
    with open(p, "wb") as f:
        f.write(content)
    return d, p, EditStore(os.path.join(d, "programma", "bewerkingen.db"))


def _cleanup(d, st):
    st.close()  # Windows: open database = map niet te verwijderen
    shutil.rmtree(d)


def _files_next_to(p):
    return sorted(os.listdir(os.path.dirname(p)))


def test_roundtrip_all_fields_and_nothing_next_to_photo():
    d, p, st = _setup()
    s = EditSettings(rotation=2, flip=True, crop=(0.1, 0.2, 0.9, 0.8), crop_manual=True,
                     film_base=(0.3, 0.1, 0.04), base_source="picked", exposure=0.33,
                     cc_m=3, cc_b=-2, temperature=-0.25, clarity=0.4,
                     curve_r=((0.0, 0.0), (0.4, 0.5), (1.0, 1.0)))
    st.save(p, s)
    assert _files_next_to(p) == ["DSC00001.ARW"]  # geen json naast de foto
    st.close()
    st2 = EditStore(st.path)  # nieuwe sessie
    back = st2.load(p)
    st2.close()
    assert back == s, (back, s)
    assert isinstance(back.curve_r[1], tuple) and isinstance(back.crop, tuple)
    _cleanup(d, st)


def test_only_edited_photos_are_stored():
    d, p, st = _setup()
    s = EditSettings(crop=(0.1, 0.1, 0.9, 0.9), film_base=(0.3, 0.1, 0.04))  # alleen auto
    st.save(p, s)
    assert st.count() == 0
    s.cc_y = 1
    st.save(p, s)
    assert st.count() == 1
    s.cc_y = 0  # alles terug naar standaard: rij weer weg
    st.save(p, s)
    assert st.count() == 0 and st.load(p) is None
    for kw in ({"crop_manual": True}, {"base_source": "picked"}, {"base_source": "copied"},
               {"rotation": 2}, {"flip": True}):
        t = EditSettings(crop=(0.1, 0.1, 0.9, 0.9), film_base=(0.3, 0.1, 0.04), **kw)
        assert sidecar.is_edited(t), kw
    _cleanup(d, st)


def test_found_again_after_moving_folder():
    d, p, st = _setup()
    st.save(p, EditSettings(exposure=0.5))
    moved = os.path.join(d, "verplaatst", "rol 1")
    shutil.move(os.path.dirname(p), moved)
    newp = os.path.join(moved, "DSC00001.ARW")
    assert st.load(newp).exposure == 0.5   # op naam + grootte teruggevonden
    assert st.load(newp).exposure == 0.5   # en nu ook op het nieuwe pad
    assert st.count() == 1
    # andere foto met dezelfde naam maar andere inhoud: niet verwarren
    other = os.path.join(d, "ander", "DSC00001.ARW")
    os.makedirs(os.path.dirname(other))
    with open(other, "wb") as f:
        f.write(b"iets anders, andere grootte")
    assert st.load(other) is None
    _cleanup(d, st)


def test_old_json_next_to_photo_is_taken_over_and_removed():
    d, p, st = _setup()
    with open(sidecar.sidecar_path(p), "w", encoding="utf-8") as f:
        json.dump({"version": 1, "settings": {"exposure": 0.25, "cc_c": 2,
                                              "nieuw_in_later_versie": 1, "cc_m": "kapot"}}, f)
    s = st.load(p)
    assert s.exposure == 0.25 and s.cc_c == 2 and s.cc_m == 0
    assert _files_next_to(p) == ["DSC00001.ARW"]  # oud bestand weg
    st2 = EditStore(st.path)
    assert st.count() == 1 and st2.load(p).cc_c == 2
    st2.close()
    # kapot oud bestand: genegeerd en opgeruimd
    with open(sidecar.sidecar_path(p), "w", encoding="utf-8") as f:
        f.write("{ half")
    assert st.load(p).cc_c == 2  # database wint
    assert _files_next_to(p) == ["DSC00001.ARW"]
    _cleanup(d, st)


def test_trash_and_restore_keep_edits():
    d, p, st = _setup()
    st.save(p, EditSettings(cc_c=2))
    moved = move_to_trash(p, os.path.dirname(p))
    assert [os.path.basename(t) for _, t in moved] == ["DSC00001.ARW"]
    restore_from_trash(moved)
    assert st.load(p).cc_c == 2
    _cleanup(d, st)


def test_data_dir_is_program_folder():
    old = os.environ.pop("NEGCONV_DATA_DIR", None)
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        assert os.path.normcase(data_dir()) == os.path.normcase(root)  # broncode: projectmap
    finally:
        if old is not None:
            os.environ["NEGCONV_DATA_DIR"] = old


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
