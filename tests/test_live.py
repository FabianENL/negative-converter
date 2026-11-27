"""Live mode: herkennen van nieuwe foto's in een map (met nep-tijd, geen scans nodig).

Draaien:  .venv\\Scripts\\python.exe tests\\test_live.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from negconv.live import LiveFolder, move_to_trash, restore_from_trash  # noqa: E402


def _write(d, name, data=b"x" * 100):
    p = os.path.join(d, name)
    with open(p, "wb") as f:
        f.write(data)
    return os.path.normpath(p)


def _names(events):
    return [(e[0],) + tuple(os.path.basename(x) for x in e[1:]) for e in events]


def test_existing_files_ignored_and_new_file_after_stable():
    with tempfile.TemporaryDirectory() as d:
        _write(d, "OUD.ARW")
        lf = LiveFolder(d)
        _write(d, "A.ARW")
        assert lf.scan(0.0) == []                      # net gezien: nog niet stabiel
        assert _names(lf.scan(1.5)) == [("add", "A.ARW")]
        assert lf.scan(3.0) == []                      # niet nog een keer


def test_growing_file_waits():
    with tempfile.TemporaryDirectory() as d:
        lf = LiveFolder(d)
        p = _write(d, "A.ARW", b"x" * 10)
        lf.scan(0.0)
        with open(p, "ab") as f:
            f.write(b"y" * 10)                         # wordt nog geschreven
        os.utime(p, ns=(1, 10**9))
        assert lf.scan(1.2) == []
        assert _names(lf.scan(2.5)) == [("add", "A.ARW")]


def test_raw_and_jpg_together_only_raw():
    with tempfile.TemporaryDirectory() as d:
        lf = LiveFolder(d)
        _write(d, "DSC1.JPG")
        _write(d, "DSC1.ARW")
        lf.scan(0.0)
        assert _names(lf.scan(1.5)) == [("add", "DSC1.ARW")]
        assert lf.scan(10.0) == []                     # JPG blijft genegeerd


def test_jpg_waits_for_raw_that_arrives_later():
    with tempfile.TemporaryDirectory() as d:
        lf = LiveFolder(d)
        _write(d, "DSC2.JPG")
        lf.scan(0.0)
        assert lf.scan(1.5) == []                      # JPG klaar, maar wacht op een RAW
        _write(d, "DSC2.ARW")
        lf.scan(2.0)
        assert _names(lf.scan(3.5)) == [("add", "DSC2.ARW")]
        assert lf.scan(10.0) == []


def test_jpg_alone_after_grace_and_late_raw_replaces():
    with tempfile.TemporaryDirectory() as d:
        lf = LiveFolder(d)
        _write(d, "DSC3.JPG")
        lf.scan(0.0)
        assert lf.scan(2.0) == []
        assert _names(lf.scan(4.5)) == [("add", "DSC3.JPG")]
        _write(d, "DSC3.ARW")                          # RAW komt (veel) later toch nog
        lf.scan(5.0)
        assert _names(lf.scan(6.5)) == [("replace", "DSC3.JPG", "DSC3.ARW")]


def test_multiple_in_name_order_and_ignored_export():
    with tempfile.TemporaryDirectory() as d:
        lf = LiveFolder(d)
        lf.ignore([os.path.join(d, "EXPORT.jpg")])
        for n in ("C.ARW", "A.ARW", "B.ARW"):
            _write(d, n)
        _write(d, "EXPORT.jpg")
        _write(d, "notitie.txt")
        os.makedirs(os.path.join(d, "positief"))
        _write(os.path.join(d, "positief"), "X.ARW")   # submap telt niet
        lf.scan(0.0)
        assert _names(lf.scan(1.5)) == [("add", "A.ARW"), ("add", "B.ARW"), ("add", "C.ARW")]
        assert lf.scan(10.0) == []


def test_move_to_trash_with_sibling_and_name_clash():
    with tempfile.TemporaryDirectory() as d:
        lf = LiveFolder(d)
        raw = _write(d, "DSC5.ARW")
        _write(d, "DSC5.JPG")
        _write(d, "DSC6.ARW")
        moved = move_to_trash(raw, d)
        assert sorted(os.path.basename(t) for _, t in moved) == ["DSC5.ARW", "DSC5.JPG"]
        assert sorted(os.listdir(d)) == ["DSC6.ARW", "prullenbak"]
        # nog een keer een DSC5.ARW: oude in de prullenbak blijft staan
        moved2 = move_to_trash(_write(d, "DSC5.ARW"), d)
        assert os.path.basename(moved2[0][1]) == "DSC5 (2).ARW"
        lf.scan(0.0)
        assert [os.path.basename(e[1]) for e in lf.scan(1.5)] == ["DSC6.ARW"]  # prullenbak telt niet
        # terugzetten (laatste verwijdering) en daarna de eerste
        restore_from_trash(moved2)
        try:  # eerste DSC5.ARW kan niet terug: de plek is weer bezet → niets overschrijven
            restore_from_trash(moved)
            assert False, "had moeten weigeren"
        except FileExistsError:
            pass
        assert os.path.exists(moved[0][1]) and os.path.exists(moved[1][1])
        os.remove(raw)
        restore_from_trash(moved)
        assert sorted(os.listdir(d)) == ["DSC5.ARW", "DSC5.JPG", "DSC6.ARW", "prullenbak"]
        assert lf.scan(5.0) == []  # teruggezet = geen nieuwe foto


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
