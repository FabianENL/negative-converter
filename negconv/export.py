"""Exporteren van positieven op volle resolutie."""
from __future__ import annotations

import os
from dataclasses import replace

import cv2
import numpy as np

from . import processing as proc
from .imageio import load_full, load_working

FORMATS = {
    "jpg": ("JPG (8-bit)", ".jpg"),
    "tif": ("TIFF (16-bit)", ".tif"),
}
CHUNK_ROWS = 256  # in stroken verwerken houdt het geheugengebruik laag


def output_paths(path: str, out_dir: str, formats) -> list[str]:
    stem = os.path.splitext(os.path.basename(path))[0]
    return [os.path.join(out_dir, stem + FORMATS[f][1]) for f in formats]


def _write(path: str, rgb: np.ndarray, params=()):
    ok, buf = cv2.imencode(os.path.splitext(path)[1], cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), params)
    if not ok:
        raise IOError(f"Kan {os.path.basename(path)} niet schrijven")
    buf.tofile(path)  # tofile werkt ook met niet-ASCII paden


def export_photo(path: str, settings: proc.EditSettings, out_dir: str, formats,
                 jpg_quality: int = 95) -> list[str]:
    """Rendert één foto op volle resolutie en schrijft de gekozen formaten."""
    s = replace(settings)
    # Witpunt e.d. op het werkbeeld bepalen, net als de preview, zodat het resultaat gelijk is
    work = proc.oriented(load_working(path), s.rotation, s.flip)
    if s.crop is None:
        s.crop = proc.auto_crop(work)
    if s.film_base is None:
        s.film_base = proc.estimate_film_base(work, s.crop)
    pp = proc.positive_params(work, s.crop, s.film_base, s.auto_balance)
    del work

    full = proc.apply_crop(proc.oriented(load_full(path), s.rotation, s.flip), s.crop)
    out = np.empty(full.shape, np.float32)
    h, w = full.shape[:2]
    rows = max(CHUNK_ROWS, 4 * proc.positive_pad(s))  # grote marge (helderheid): grotere stroken
    for y in range(0, h, rows):
        y1 = min(h, y + rows)
        out[y:y1] = proc.render_positive_region(full, 0, y, w, y1, s.film_base, pp, s)
    del full

    os.makedirs(out_dir, exist_ok=True)
    written = []
    for fmt, target in zip(formats, output_paths(path, out_dir, formats)):
        if fmt == "jpg":
            _write(target, (out * 255 + 0.5).astype(np.uint8),
                   [cv2.IMWRITE_JPEG_QUALITY, int(jpg_quality)])
        elif fmt == "tif":
            _write(target, (out * 65535 + 0.5).astype(np.uint16))
        written.append(target)
    return written
