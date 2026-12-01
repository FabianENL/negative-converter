"""Live mode: herkennen van nieuwe foto's in een map (met nep-tijd, geen scans nodig).

Draaien:  .venv\\Scripts\\python.exe tests\\test_live.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import date  # noqa: E402

from negconv.live import (  # noqa: E402
    LiveFolder, Roll, clean_name, move_to_trash, restore_from_trash, roll_name,
)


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


def test_roll_name_and_folders():
    d0 = date(2026, 12, 1)
    assert roll_name(d0, "Kodak Portra 400", True, "Lissabon") == \
        "01-12-2026 Kodak Portra 400 verlopen Lissabon"
    assert roll_name(d0, "  Fuji C200 ", False, "") == "01-12-2026 Fuji C200"
    assert roll_name(d0) == "01-12-2026"
    # tekens die Windows niet toestaat in een mapnaam, punt/spatie aan het eind
    assert clean_name('strand: "zon"/zee?. ') == "strand zonzee"
    assert clean_name("a" + chr(92) + "b|c*") == "abc"
    with tempfile.TemporaryDirectory() as d:
        roll = Roll(os.path.join(d, "2026-12-01 Portra"))
        roll.create()
        assert sorted(os.listdir(roll.root)) == ["export", "scans"]
        assert roll.name == "2026-12-01 Portra"
        roll.create()  # bestaat al: geen fout


def test_roll_open_existing():
    with tempfile.TemporaryDirectory() as d:
        roll = Roll(os.path.join(d, "01-12-2026 Portra"))
        assert not roll.exists()
        roll.create()
        for n in ("B.ARW", "B.JPG", "a.jpg", "C.ARW", "notitie.txt"):
            _write(roll.scans, n)
        os.makedirs(os.path.join(roll.scans, "sub.ARW"))  # map telt niet
        # rolmap zelf, of per ongeluk 'scans'/'export' gekozen: altijd dezelfde rol
        for chosen in (roll.root, roll.scans, roll.export):
            r = Roll.from_folder(chosen)
            assert r.root == roll.root and r.exists(), chosen
        # map zonder 'scans' erin: geen rol (de app vraagt dan of hij er een moet worden)
        loose = os.path.join(d, "los")
        os.makedirs(loose)
        assert not Roll.from_folder(loose).exists()
        # RAW+JPG met dezelfde naam: alleen de RAW; op naam
        assert [os.path.basename(p) for p in roll.photos()] == ["a.jpg", "B.ARW", "C.ARW"]
        assert Roll(os.path.join(d, "bestaat-niet")).photos() == []


def test_roll_moves_new_photos_to_scans():
    with tempfile.TemporaryDirectory() as d:
        live, scans = os.path.join(d, "live"), os.path.join(d, "rol", "scans")
        os.makedirs(live)
        _write(live, "OUD.ARW")                     # stond er al: blijft staan
        lf = LiveFolder(live)
        lf.move_to = scans
        _write(live, "A.ARW")
        _write(live, "A.JPG")                       # RAW+JPG: JPG gaat mee, niet in de wachtrij
        lf.scan(0.0)
        ev = lf.scan(1.5)
        assert ev == [("add", os.path.join(scans, "A.ARW"))]
        lf.scan(6.0)
        assert sorted(os.listdir(scans)) == ["A.ARW", "A.JPG"]
        assert sorted(os.listdir(live)) == ["OUD.ARW"]
        # alleen JPG, later de RAW: vervangen met de nieuwe paden in scans
        _write(live, "B.JPG")
        lf.scan(7.0)
        assert _names(lf.scan(12.0)) == [("add", "B.JPG")]
        _write(live, "B.ARW")
        lf.scan(13.0)
        ev = lf.scan(14.5)
        assert ev == [("replace", os.path.join(scans, "B.JPG"), os.path.join(scans, "B.ARW"))]
        # zelfde naam bestaat al in scans (bv. teller camera opnieuw begonnen)
        _write(live, "A.ARW")
        lf.scan(20.0)
        assert _names(lf.scan(21.5)) == [("add", "A (2).ARW")]
        # nieuwe rol: volgende foto naar de nieuwe map
        scans2 = os.path.join(d, "rol2", "scans")
        lf.move_to = scans2
        _write(live, "C.ARW")
        lf.scan(30.0)
        assert lf.scan(31.5) == [("add", os.path.join(scans2, "C.ARW"))]
        assert os.listdir(live) == ["OUD.ARW"]
        # alleen-JPG met dezelfde naam als een eerdere JPG: ook een nieuwe foto
        for t0 in (40.0, 50.0):
            _write(live, "D.JPG")
            lf.scan(t0)
            assert len(lf.scan(t0 + 5)) == 1
        assert sorted(os.listdir(scans2)) == ["C.ARW", "D (2).JPG", "D.JPG"]


def test_roll_scans_is_live_folder_no_loop():
    """Live-map = scans van de rol: niet verplaatsen (anders 'X (2)', 'X (3)', … eindeloos)."""
    with tempfile.TemporaryDirectory() as d:
        lf = LiveFolder(d)
        lf.move_to = d + os.sep
        _write(d, "A.ARW")
        lf.scan(0.0)
        assert _names(lf.scan(1.5)) == [("add", "A.ARW")]
        assert lf.scan(3.0) == [] and lf.scan(5.0) == []
        assert os.listdir(d) == ["A.ARW"]


def test_roll_move_retried_when_locked():
    """Op Windows kan een bestand dat nog open staat niet verplaatst worden: later opnieuw."""
    with tempfile.TemporaryDirectory() as d:
        live, scans = os.path.join(d, "live"), os.path.join(d, "scans")
        os.makedirs(live)
        lf = LiveFolder(live)
        lf.move_to = scans
        p = _write(live, "A.ARW")
        lf.scan(0.0)
        f = open(p, "rb")  # houdt het bestand open (zoals camera-software)
        try:
            locked = lf.scan(1.5)
        finally:
            f.close()
        if os.name == "nt":
            assert locked == [] and os.path.exists(p)
            assert lf.scan(2.0) == [("add", os.path.join(scans, "A.ARW"))]
        assert os.listdir(live) == []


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
