"""Snelle controles van de beeldverwerking met een synthetisch negatief (geen scans nodig).

Draaien:  .venv\\Scripts\\python.exe tests\\test_processing.py
(Ook pytest-compatibel als pytest geïnstalleerd is.)
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from negconv import processing as P  # noqa: E402

BASE = np.array([0.80, 0.45, 0.25], np.float32)  # oranje masker


def synthetic_negative():
    """Grijze verloopscène als kleurnegatief: houder (donker), filmrand, beeld.

    Per kanaal een andere filmgamma, zoals bij echte kleurnegatieffilm.
    """
    h, w = 1300, 2000
    img = np.full((h, w, 3), 0.01, np.float32)
    img[100:1200, 60:1940] = BASE
    xx = np.mgrid[0:1000, 0:1700][1]
    scene = 0.03 + 0.9 * xx / 1700                       # grijswaarden, links donker
    stops = np.log2(scene)[..., None]
    d = (stops + 7) * 0.301 * np.array([0.55, 0.6, 0.65])
    rng = np.random.default_rng(0)
    img[150:1150, 150:1850] = BASE * 10 ** (-d) + rng.normal(0, 0.001, (1000, 1700, 3))
    return np.clip(img, 1e-4, 1).astype(np.float32)


def _settings(img):
    s = P.EditSettings()
    s.crop = P.auto_crop(img)
    s.film_base = P.sample_color(img, 0.05, 0.5)  # pipet op de filmrand
    return s


def test_auto_crop_within_frame():
    img = synthetic_negative()
    x0, y0, x1, y1 = P.auto_crop(img)
    # beeld: x 0.075..0.925, y 0.115..0.885 -> kader moet daarbinnen (of op de filmrand) vallen
    assert 0.02 < x0 < 0.12 and 0.88 < x1 < 0.98, (x0, x1)
    assert 0.07 < y0 < 0.16 and 0.84 < y1 < 0.93, (y0, y1)


def test_pick_and_estimate_film_base():
    img = synthetic_negative()
    picked = np.array(P.sample_color(img, 0.05, 0.5))
    assert np.allclose(picked, BASE, atol=0.01), picked
    est = np.array(P.estimate_film_base(img, P.auto_crop(img)))
    assert np.allclose(est, BASE, atol=0.03), est


def test_grey_stays_neutral():
    img = synthetic_negative()
    s = _settings(img)
    idx, stops = P.positive_index(img, s.crop, s.film_base, True)
    out = P.preview_positive(idx, stops, s).astype(float)
    h, w = out.shape[:2]
    for fx in (0.2, 0.5, 0.8):
        rgb = out[h // 4:3 * h // 4, int(w * fx) - 20:int(w * fx) + 20].reshape(-1, 3).mean(0)
        assert rgb.max() - rgb.min() < 6, (fx, rgb)  # grijs blijft grijs (max ~2%)
    left = out[:, w // 10].mean()
    right = out[:, 9 * w // 10].mean()
    assert left < right, "verloop moet van donker naar licht lopen"


def test_rotate_crop_roundtrip():
    c = (0.1, 0.2, 0.7, 0.9)
    for k in (1, 2, 3):
        assert np.allclose(P.rotate_crop(P.rotate_crop(c, k), -k), c)


def test_chunked_render_has_no_seams_and_preview_matches_export():
    img = synthetic_negative()
    s = _settings(img)
    s.chroma_nr, s.exposure, s.saturation = 1.0, 0.3, 0.2
    pp = P.positive_params(img, s.crop, s.film_base, True)
    c = np.ascontiguousarray(P.apply_crop(img, s.crop))
    whole = P.render_positive(c, s.film_base, pp, s)
    h, w = c.shape[:2]
    parts = np.vstack([P.render_positive_region(c, 0, y, w, min(h, y + 256), s.film_base, pp, s)
                       for y in range(0, h, 256)])
    assert np.abs(parts - whole).max() < 1e-3
    fast = P.render_positive_region(c, 0, 0, w, h, s.film_base, pp, s, fast=True).astype(int)
    assert np.abs(fast - (whole * 255 + 0.5).astype(int)).max() <= 1


def test_chroma_nr_keeps_luminance():
    rng = np.random.default_rng(1)
    x = np.full((200, 200, 3), 0.5, np.float32) + rng.normal(0, 0.05, (200, 200, 3)).astype(np.float32)
    y = P.chroma_denoise(x, 1.0)
    w = P._NR_LUMA
    assert np.allclose(x @ w, y @ w, atol=1e-5)                       # helderheid ongewijzigd
    assert (y - (y @ w)[..., None]).std() < 0.3 * (x - (x @ w)[..., None]).std()  # kleurruis weg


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
