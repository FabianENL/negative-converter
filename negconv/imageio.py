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


_SRGB_TO_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                         [0.2126729, 0.7151522, 0.0721750],
                         [0.0193339, 0.1191920, 0.9503041]])


def _cam_to_srgb(raw) -> np.ndarray:
    """Camera-RGB (witgebalanceerd) -> lineair sRGB, zoals dcraw/LibRaw dat afleidt."""
    xyz_to_cam = np.asarray(raw.rgb_xyz_matrix, np.float64)[:3]
    if not np.any(xyz_to_cam):
        return np.eye(3)
    cam_from_srgb = xyz_to_cam @ _SRGB_TO_XYZ
    cam_from_srgb /= cam_from_srgb.sum(axis=1, keepdims=True)
    return np.linalg.inv(cam_from_srgb)


def _load_raw(path: str, half_size: bool = True) -> np.ndarray:
    """RAW -> lineair sRGB zonder afkappen.

    LibRaw levert alleen camerakanalen (geen witbalans, geen matrix), want die stappen
    kappen in 16-bit af — juist het rode kanaal van het oranje filmmasker. Witbalans en
    matrix doen we daarna in float. Alles wordt geschaald naar max 1.0; pixels die op de
    sensor verzadigd zijn worden exact (1, 1, 1) (SATURATED).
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
        matrix = _cam_to_srgb(raw)
    if not np.all(wb > 0):
        wb = np.ones(3)
    wb /= wb[1]

    saturated = cam.max(axis=2) >= 65535 * 0.99
    m = (matrix * wb[None, :]).astype(np.float32) / 65535.0  # wb eerst, dan matrix
    img = cam.reshape(-1, 3).astype(np.float32) @ m.T
    del cam
    img = img.reshape(saturated.shape + (3,))
    scale = float(np.clip(m, 0, None).sum(axis=1).max()) * 65535.0  # grootst mogelijke waarde
    img /= scale
    np.clip(img, 0.0, 1.0, out=img)
    img[saturated] = 1.0
    return img


def load_working(path: str, max_size: int = 2000) -> np.ndarray:
    """Laadt een foto als lineaire RGB float32 (0..1), verkleind voor bewerken."""
    if is_raw(path):
        img = _load_raw(path)
    else:
        rgb = _decode_bitmap(path, cv2.IMREAD_COLOR | cv2.IMREAD_ANYDEPTH)
        maxval = 65535.0 if rgb.dtype == np.uint16 else 255.0
        img = srgb_to_linear(rgb.astype(np.float32) / maxval)
    return np.ascontiguousarray(_resize_max(img, max_size), dtype=np.float32)


def load_full(path: str) -> np.ndarray:
    """Laadt een foto op volle resolutie als lineaire RGB float32 (voor export)."""
    if is_raw(path):
        return _load_raw(path, half_size=False)
    rgb = _decode_bitmap(path, cv2.IMREAD_COLOR | cv2.IMREAD_ANYDEPTH)
    maxval = 65535.0 if rgb.dtype == np.uint16 else 255.0
    return srgb_to_linear(rgb.astype(np.float32) / maxval)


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
