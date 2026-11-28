"""Tests voor het inlezen van JPG/TIFF (bitmaps). Geen scans nodig."""
import os
import shutil
import sys
import tempfile

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from negconv import imageio  # noqa: E402


def _write_jpg(rgb: np.ndarray) -> tuple[str, str]:
    d = tempfile.mkdtemp(prefix="imgio_")
    p = os.path.join(d, "neg.png")  # verliesvrij, zelfde bitmap-route als JPG
    cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))[1].tofile(p)
    return d, p


def test_unmix_keeps_white_grey_and_range():
    rgb = np.zeros((4, 4, 3), np.uint8)
    rgb[0] = 255            # wit
    rgb[1] = 128            # grijs
    rgb[2] = (255, 0, 0)    # puur rood
    rgb[3] = (0, 0, 0)
    d, p = _write_jpg(rgb)
    img = imageio.load_working(p)
    assert np.allclose(img[0], 1.0, atol=1e-3), img[0]
    assert np.allclose(img[1], img[1].mean(), atol=1e-3), img[1]  # grijs blijft grijs
    assert img.min() >= 0 and img.max() <= 1.0 + 1e-6
    r = img[2, 0]
    assert r[0] > r[1] > 0 and r[2] > 0, r  # rood blijft het sterkst, maar minder gescheiden
    full = imageio.load_full(p)
    assert np.allclose(full, img, atol=1e-6)  # export leest hetzelfde
    shutil.rmtree(d)


def test_clipped_channel_detected():
    rng = np.random.default_rng(1)
    rgb = rng.integers(60, 200, (40, 40, 3)).astype(np.uint8)
    rgb[:30, :, 0] = 255    # 75% rood afgekapt, zoals een camera-JPG van een oranje negatief
    d, p = _write_jpg(rgb)
    frac = imageio.bitmap_clipped(imageio.load_working(p))
    assert abs(frac[0] - 0.75) < 0.01 and frac[1] < 0.01 and frac[2] < 0.01, frac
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
