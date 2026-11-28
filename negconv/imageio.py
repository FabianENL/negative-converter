"""Inlezen van RAW- en bitmapbestanden naar lineaire float32 RGB."""
from __future__ import annotations

import os

import cv2
import numpy as np
import rawpy

RAW_EXTS = {
    ".nef", ".nrw", ".cr2", ".cr3", ".crw", ".arw", ".srf", ".sr2", ".raf",
    ".orf", ".rw2", ".pef", ".dng", ".srw", ".x3f", ".3fr", ".iiq", ".erf",
    ".kdc", ".mef", ".mos", ".mrw", ".raw", ".rwl",
}
BITMAP_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
SUPPORTED_EXTS = RAW_EXTS | BITMAP_EXTS


def ext_of(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def is_supported(path: str) -> bool:
    return ext_of(path) in SUPPORTED_EXTS


def is_raw(path: str) -> bool:
    return ext_of(path) in RAW_EXTS


def srgb_to_linear(x: np.ndarray) -> np.ndarray:
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4)).astype(np.float32)


def _decode_bitmap(path: str, flags: int) -> np.ndarray:
    # np.fromfile + imdecode werkt ook met niet-ASCII paden op Windows
    data = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(data, flags)
    if img is None:
        raise ValueError(f"Kan afbeelding niet lezen: {os.path.basename(path)}")
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


def _resize_max(img: np.ndarray, max_size: int) -> np.ndarray:
    h, w = img.shape[:2]
    scale = max_size / max(h, w)
    if scale < 1.0:
        img = cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    return img


def _load_raw(path: str, half_size: bool = True) -> np.ndarray:
    """RAW -> lineaire camera-RGB (alleen witbalans), zonder afkappen.

    Bewust GEEN camera->sRGB-matrix vóór de inversie. Die matrix is gemaakt voor gewone
    scènes en mengt de kanalen sterk (diagonaal ~1,5, negatieve kruistermen). Op een
    negatief, vóór de logaritme en de zwart/witpuntrekking per kanaal, gaf dat oververzadigde
    kleuren en zweem (gemeten op 65 scans: 21% van de pixels met een afgekapt kanaal, nu 6%).
    Inverteren in camera-RGB doet een "scanner" ook; de filmbasis-normalisatie maakt de
    witbalans daarna toch neutraal.

    LibRaw levert alleen camerakanalen (user_wb 1, output_color raw), want witbalans in
    16-bit kapt juist het rode kanaal van het oranje masker af. Alles wordt geschaald naar
    max 1.0; pixels die op de sensor verzadigd zijn worden exact (1, 1, 1) (SATURATED).
    """
    with open(path, "rb") as f, rawpy.imread(f) as raw:
        cam = raw.postprocess(
            half_size=half_size,
            gamma=(1, 1),
            no_auto_bright=True,
            output_bps=16,
            user_wb=[1.0, 1.0, 1.0, 1.0],
            output_color=rawpy.ColorSpace.raw,
            adjust_maximum_thr=0.0,
        )
        wb = np.asarray(raw.camera_whitebalance[:3], np.float64)
    if not np.all(wb > 0):
        wb = np.ones(3)

    saturated = cam.max(axis=2) >= 65535 * 0.99
    gain = (wb / wb.max() / 65535.0).astype(np.float32)  # grootste waarde wordt 1.0
    img = cam.astype(np.float32)
    del cam
    img *= gain
    img[saturated] = 1.0
    return img


# JPG/TIFF: de camera (of scanner) heeft er al een kleurmatrix in verwerkt die de kanalen
# sterk scheidt (verzadigt). Bij RAW keren we het negatief om in camera-RGB, zónder die
# matrix (zie _load_raw). Voor bitmaps rekenen we hem bij benadering terug met de inverse van
# een typische cameramatrix (afgeleid van de Sony-matrix; die van andere merken lijken erop).
# Alle termen positief, rijen tellen op tot 1: wit blijft wit, nooit negatieve waarden.
# Getest op uit ARW nagemaakte JPG's: kleurverschil met de ARW-route ΔE 20 -> 12; lampen
# niet meer groen. Raakt de RAW-route niet.
BITMAP_UNMIX = np.array([[0.674, 0.167, 0.159],
                         [0.085, 0.691, 0.224],
                         [0.019, 0.206, 0.775]], np.float32)
_BITMAP_REMIX = np.linalg.inv(BITMAP_UNMIX).astype(np.float32)


def _load_bitmap(path: str) -> np.ndarray:
    """JPG/TIFF/PNG -> lineaire 'camera-achtige' RGB (sRGB-gamma eraf, matrix terug)."""
    rgb = _decode_bitmap(path, cv2.IMREAD_COLOR | cv2.IMREAD_ANYDEPTH)
    maxval = 65535.0 if rgb.dtype == np.uint16 else 255.0
    lin = srgb_to_linear(rgb.astype(np.float32) / maxval)
    return cv2.transform(lin, BITMAP_UNMIX)


def bitmap_clipped(img: np.ndarray) -> np.ndarray:
    """Aandeel pixels per kanaal (R, G, B) dat in het oorspronkelijke bestand op het
    maximum stond (afgekapt). img = uitsnede zoals _load_bitmap die geeft."""
    orig = cv2.transform(np.ascontiguousarray(img, np.float32), _BITMAP_REMIX)
    return (orig >= 0.98).reshape(-1, 3).mean(axis=0)


def load_working(path: str, max_size: int = 2000) -> np.ndarray:
    """Laadt een foto als lineaire RGB float32 (0..1), verkleind voor bewerken."""
    img = _load_raw(path) if is_raw(path) else _load_bitmap(path)
    return np.ascontiguousarray(_resize_max(img, max_size), dtype=np.float32)


def load_full(path: str) -> np.ndarray:
    """Laadt een foto op volle resolutie als lineaire RGB float32 (voor export)."""
    if is_raw(path):
        return _load_raw(path, half_size=False)
    return _load_bitmap(path)


def full_size(path: str) -> tuple[int, int]:
    """(breedte, hoogte) van het beeld op volle resolutie, zonder het te ontwikkelen."""
    if is_raw(path):
        with open(path, "rb") as f, rawpy.imread(f) as raw:
            s = raw.sizes
        w, h = s.width, s.height
        return (h, w) if s.flip in (5, 6) else (w, h)  # staand opgenomen
    img = _decode_bitmap(path, cv2.IMREAD_COLOR)
    return img.shape[1], img.shape[0]


def load_thumbnail(path: str, size: int = 256) -> np.ndarray:
    """Snelle thumbnail als uint8 RGB (ingebedde JPEG bij RAW)."""
    img = None
    if is_raw(path):
        try:
            with open(path, "rb") as f, rawpy.imread(f) as raw:
                thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                bgr = cv2.imdecode(np.frombuffer(thumb.data, np.uint8), cv2.IMREAD_REDUCED_COLOR_2)
                if bgr is not None:
                    img = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            elif thumb.format == rawpy.ThumbFormat.BITMAP:
                img = thumb.data
        except Exception:
            img = None
        if img is None:
            with open(path, "rb") as f, rawpy.imread(f) as raw:
                img = raw.postprocess(half_size=True, use_camera_wb=True, output_bps=8)
    else:
        img = _decode_bitmap(path, cv2.IMREAD_REDUCED_COLOR_4)
    return np.ascontiguousarray(_resize_max(img, size), dtype=np.uint8)
