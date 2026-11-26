"""Beeldverwerking: inversie negatief -> positief, filmbasis, auto-crop.

Alle invoerbeelden zijn lineaire RGB float32 (0..1), formaat HxWx3.
Uitsnedes (crop) zijn genormaliseerd: (x0, y0, x1, y1) in 0..1.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

Crop = tuple[float, float, float, float]
FULL_CROP: Crop = (0.0, 0.0, 1.0, 1.0)


@dataclass
class EditSettings:
    rotation: int = 0                 # aantal keer 90° tegen de klok in (np.rot90 k)
    crop: Crop | None = None          # None = nog automatisch bepalen
    film_base: tuple[float, float, float] | None = None  # lineaire RGB van de filmbasis
    base_source: str = "auto"         # "auto" of "picked"
    auto_balance: bool = True         # per kanaal witpunt bepalen
    exposure: float = 0.0             # stops
    contrast: float = 0.0             # -1..1
    saturation: float = 0.0           # -1..1 (0 = standaard)
    chroma_nr: float = 0.0            # kleurruisonderdrukking 0..1


# --------------------------------------------------------------------------- LUT's
LUT_SIZE = 4096


def srgb_encode(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


_SRGB_LUT = (srgb_encode(np.linspace(0.0, 1.0, LUT_SIZE)) * 255 + 0.5).astype(np.uint8)


def linear_to_display(img: np.ndarray) -> np.ndarray:
    idx = np.clip(img * (LUT_SIZE - 1), 0, LUT_SIZE - 1).astype(np.uint16)
    return _SRGB_LUT[idx]


def color_to_display(rgb) -> tuple[int, int, int]:
    v = srgb_encode(np.asarray(rgb, np.float64)) * 255
    return tuple(int(round(c)) for c in v)


# --------------------------------------------------------------------------- geometrie
def rotated(img: np.ndarray, k: int) -> np.ndarray:
    k %= 4
    return np.ascontiguousarray(np.rot90(img, k)) if k else img


def rotate_crop(crop: Crop, delta: int) -> Crop:
    """Draait een genormaliseerde uitsnede mee met np.rot90(img, delta)."""
    x0, y0, x1, y1 = crop
    for _ in range(delta % 4):  # één stap tegen de klok in
        x0, y0, x1, y1 = y0, 1 - x1, y1, 1 - x0
    return (x0, y0, x1, y1)


def crop_pixels(shape, crop: Crop) -> tuple[int, int, int, int]:
    h, w = shape[:2]
    x0 = int(round(np.clip(crop[0], 0, 1) * w))
    y0 = int(round(np.clip(crop[1], 0, 1) * h))
    x1 = int(round(np.clip(crop[2], 0, 1) * w))
    y1 = int(round(np.clip(crop[3], 0, 1) * h))
    x1 = max(x1, x0 + 2)
    y1 = max(y1, y0 + 2)
    return x0, y0, min(x1, w), min(y1, h)


def apply_crop(img: np.ndarray, crop: Crop) -> np.ndarray:
    x0, y0, x1, y1 = crop_pixels(img.shape, crop)
    return img[y0:y1, x0:x1]


# --------------------------------------------------------------------------- filmbasis
def sample_color(img: np.ndarray, nx: float, ny: float, radius_frac: float = 0.006):
    """Mediaan kleur rond een punt (genormaliseerde coördinaten)."""
    h, w = img.shape[:2]
    r = max(2, int(radius_frac * max(h, w)))
    cx = int(np.clip(nx, 0, 1) * (w - 1))
    cy = int(np.clip(ny, 0, 1) * (h - 1))
    patch = img[max(0, cy - r):cy + r + 1, max(0, cx - r):cx + r + 1].reshape(-1, 3)
    c = np.median(patch, axis=0)
    return tuple(float(max(v, 1e-4)) for v in c)


def estimate_film_base(img: np.ndarray, crop: Crop) -> tuple[float, float, float]:
    """Schat de filmbasis.

    1. In de strook rond de uitsnede (filmrand): pixels die minder dicht zijn dan alles
       in het beeld en niet overbelicht; daarvan het meest voorkomende helderheidsniveau.
    2. Anders: de helderste (minst dichte) pixels binnen de uitsnede.
    """
    h, w = img.shape[:2]
    step = max(1, int(np.sqrt(h * w / 400_000)))
    x0, y0, x1, y1 = crop_pixels(img.shape, crop)

    inner = img[y0:y1:step, x0:x1:step].reshape(-1, 3)
    unsat = inner[inner.max(axis=1) < 0.98]  # overbelichte pixels zeggen niets over de film
    if len(unsat) > 100:
        inner = unsat
    ilum = inner.mean(axis=1)
    thr = float(np.percentile(ilum, 99.5))

    pad = int(0.08 * max(h, w))
    mask = np.zeros((h, w), bool)
    mask[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad] = True
    mask[y0:y1, x0:x1] = False
    ring = img[mask][::step * step]
    if len(ring):
        rlum = ring.mean(axis=1)
        cand = ring[(rlum > thr * 1.02) & (ring.max(axis=1) < 0.98)]
        if len(cand) >= 200:
            ll = np.log2(cand.mean(axis=1))
            hist, edges = np.histogram(ll, bins=40)
            k = int(np.argmax(hist))
            sel = cand[(ll >= edges[k]) & (ll <= edges[k + 1])]
            return tuple(float(max(v, 1e-4)) for v in np.median(sel, axis=0))

    sel = inner[ilum >= thr]
    base = sel.mean(axis=0) if len(sel) else inner.max(axis=0)
    return tuple(float(max(v, 1e-4)) for v in base)


def saturated_fraction(img: np.ndarray, crop: Crop) -> float:
    """Aandeel pixels binnen de uitsnede dat in de scan overbelicht (verzadigd) is."""
    c = apply_crop(img, crop)[::2, ::2]
    return float((c.max(axis=2) >= 0.98).mean())


# --------------------------------------------------------------------------- weergave
def render_negative(img: np.ndarray, base=None, base_level: float = 0.9,
                    ref: np.ndarray | None = None) -> np.ndarray:
    """Negatief voor weergave. Met base: filmbasis wordt neutraal lichtgrijs.

    ref: beeld waarop de helderheid wordt genormaliseerd (zonder base); voor een
    detailuitsnede is dat het hele werkbeeld, zodat de helderheid gelijk blijft.
    """
    if base is not None:
        v = img * (base_level / np.asarray(base, np.float32))
    else:
        r = img if ref is None else ref
        m = float(np.percentile(r[::4, ::4], 99.5))
        v = img * (base_level / max(m, 1e-4))
    return linear_to_display(v)


# Tooncurve ("papier"): gekozen op echte scans; zie tone_curve()
PAPER_CONTRAST = 1.3    # steilheid van de S-curve
PAPER_PIVOT = 0.47      # deze genormaliseerde dichtheid wordt middengrijs
BASE_SATURATION = 1.15  # film oogt na inversie wat vlak; schuif 0 = deze waarde
X_MIN, X_MAX = -0.25, 1.5  # bereik genormaliseerde dichtheid in de preview-LUT
_REC709 = np.array([0.2126, 0.7152, 0.0722], np.float32)

# Kleurruis: sensorruis is per pixel en per kanaal verschillend (gekleurde spikkels),
# filmkorrel zit vooral in de helderheid. Alleen het kleurdeel wordt gladgestreken.
# Gemeten op twee opnames van hetzelfde frame: sigma 2 px haalt ~80% van de kleurruis
# weg terwijl de helderheidskorrel exact gelijk blijft.
CHROMA_NR_MAX_SIGMA = 3.0  # in pixels van het origineel (volle resolutie)
NR_PAD = 10                # marge (px) die nodig is bij renderen in stukken
_NR_LUMA = np.array([0.25, 0.5, 0.25], np.float32)  # groen is het schoonste kanaal


def chroma_denoise(x: np.ndarray, strength: float, px_scale: float = 1.0) -> np.ndarray:
    """Strijkt alleen de kleurinformatie glad; helderheid (en dus korrel) blijft.

    px_scale: hoeveel originele pixels één pixel van x beslaat (werkbeeld ~3).
    """
    sigma = strength * CHROMA_NR_MAX_SIGMA / px_scale
    if sigma < 0.3:
        return x
    luma = (x @ _NR_LUMA)[..., None]
    chroma = cv2.GaussianBlur(np.ascontiguousarray(x - luma), (0, 0), sigma)
    return luma + chroma


@dataclass
class PositiveParams:
    dlo: np.ndarray   # dichtheid per kanaal die zwart wordt
    dhi: np.ndarray   # dichtheid per kanaal die wit wordt
    stops: float      # toonomvang van het negatief in stops (voor de belichtingsschuif)


def _density(c: np.ndarray, base) -> np.ndarray:
    """Dichtheid boven de filmbasis: D = -log10(T / T_base). Filmbasis = 0."""
    t = c / np.asarray(base, np.float32)
    np.clip(t, 1e-4, 1.0, out=t)
    return -np.log10(t)


def positive_params(img: np.ndarray, crop: Crop, base, auto_balance: bool) -> PositiveParams:
    """Zwart- en witpunt (dichtheid) bepaald op de uitsnede.

    Wordt op het werkbeeld berekend en ook voor de export op volle resolutie gebruikt,
    zodat export en preview hetzelfde resultaat geven. Met auto-kleurbalans per kanaal,
    wat ook de kleurzweem in schaduwen en hoge lichten neutraliseert.
    """
    c = apply_crop(img, crop)
    # Verkleinen (middelen in lineair domein) onderdrukt ruis in de percentielen
    scale = min(1.0, 500 / max(c.shape[:2]))
    small = cv2.resize(c, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    sample = _density(small, base).reshape(-1, 3)
    if auto_balance:
        dlo = np.percentile(sample, 0.1, axis=0)
        dhi = np.percentile(sample, 99.7, axis=0)
    else:
        m = sample.mean(axis=1)
        dlo = np.full(3, np.percentile(m, 0.1))
        dhi = np.full(3, np.percentile(m, 99.7))
    dhi = np.maximum(dhi, dlo + 0.05)
    # Toonomvang in stops: dichtheid / (filmgamma ~0.6 * log10(2))
    stops = float(np.clip((dhi - dlo).mean() / 0.18, 3.0, 12.0))
    return PositiveParams(dlo.astype(np.float32), dhi.astype(np.float32), stops)


def _normalized(c: np.ndarray, base, pp: PositiveParams) -> np.ndarray:
    """0 = zwartpunt, 1 = witpunt (per kanaal)."""
    return (_density(c, base) - pp.dlo) / (pp.dhi - pp.dlo)


def tone_curve(x: np.ndarray, stops: float, exposure: float, contrast: float) -> np.ndarray:
    """Genormaliseerde dichtheid -> weergavewaarde 0..1, zoals afdrukken op fotopapier.

    Belichting verschuift in log-ruimte (zoals langer/korter belichten onder de
    vergroter); daarna een S-curve met vast zwart (0) en wit (1).
    """
    x = np.clip(x + exposure / stops, 0.0, 1.0)
    x = np.power(x, np.log(0.5) / np.log(PAPER_PIVOT))
    a = PAPER_CONTRAST * (1.0 + 0.6 * contrast)
    xa = np.power(x, a)
    return xa / (xa + np.power(1.0 - x, a))


def apply_saturation(rgb: np.ndarray, saturation: float) -> np.ndarray:
    """Verzadiging rond de luminantie; saturation -1..1 (0 = standaard). float32 in/uit."""
    s = BASE_SATURATION * (1.0 + saturation)
    rgb = np.ascontiguousarray(rgb, np.float32)
    y = cv2.transform(rgb, _REC709.reshape(1, 3))       # OpenCV: veel sneller dan numpy
    out = cv2.addWeighted(rgb, s, cv2.merge([y, y, y]), 1.0 - s, 0.0)
    return np.clip(out, 0.0, 1.0, out=out)


def _to_uint8(rgb: np.ndarray) -> np.ndarray:
    return cv2.convertScaleAbs(rgb, alpha=255.0)  # afronden + begrenzen in één stap


def positive_index(img: np.ndarray, crop: Crop, base, auto_balance: bool,
                   pp: PositiveParams | None = None, chroma_nr: float = 0.0,
                   px_scale: float = 1.0):
    """Zware stap voor de preview: genormaliseerde dichtheid als LUT-index."""
    if pp is None:
        pp = positive_params(img, crop, base, auto_balance)
    x = chroma_denoise(_normalized(apply_crop(img, crop), base, pp), chroma_nr, px_scale)
    return _x_to_index(x), pp.stops


def positive_lut(stops: float, exposure: float, contrast: float) -> np.ndarray:
    """Lichte stap voor de preview: LUT-index -> weergavewaarde (float32 0..1)."""
    x = np.linspace(X_MIN, X_MAX, LUT_SIZE)
    return tone_curve(x, stops, exposure, contrast).astype(np.float32)


def _x_to_index(x: np.ndarray) -> np.ndarray:
    idx = (x - X_MIN) * ((LUT_SIZE - 1) / (X_MAX - X_MIN))
    return np.clip(idx, 0, LUT_SIZE - 1, out=idx).astype(np.uint16)


def preview_positive(idx: np.ndarray, stops: float, s: "EditSettings") -> np.ndarray:
    rgb = positive_lut(stops, s.exposure, s.contrast)[idx]
    return _to_uint8(apply_saturation(rgb, s.saturation))


def preview_positive_full(c: np.ndarray, base, pp: PositiveParams, s: "EditSettings") -> np.ndarray:
    """Snelle schermversie op volle resolutie (100%-weergave): via dezelfde LUT als de
    preview. Afwijking t.o.v. de exacte export is kleiner dan één 8-bit stap."""
    x = chroma_denoise(_normalized(c, base, pp), s.chroma_nr)
    return preview_positive(_x_to_index(x), pp.stops, s)


def render_positive(c: np.ndarray, base, pp: PositiveParams, s: "EditSettings") -> np.ndarray:
    """Exacte (niet-gekwantiseerde) versie voor export: uitsnede -> sRGB float32 0..1.

    c op volle resolutie. Bij renderen in stukken NR_PAD marge meegeven (zie
    render_positive_region), anders ontstaan naden door de kleurruisfilter.
    """
    x = chroma_denoise(_normalized(c, base, pp), s.chroma_nr)
    rgb = tone_curve(x, pp.stops, s.exposure, s.contrast)
    return apply_saturation(rgb.astype(np.float32), s.saturation)


def render_positive_region(img: np.ndarray, x0: int, y0: int, x1: int, y1: int, base,
                           pp: PositiveParams, s: "EditSettings", fast: bool = False):
    """render_positive voor een rechthoek uit img, met marge zodat filters naadloos zijn.

    fast=True: snelle schermversie (uint8) voor de 100%-weergave.
    """
    h, w = img.shape[:2]
    pad = NR_PAD if s.chroma_nr > 0 else 0
    px0, py0 = max(0, x0 - pad), max(0, y0 - pad)
    px1, py1 = min(w, x1 + pad), min(h, y1 + pad)
    render = preview_positive_full if fast else render_positive
    out = render(np.ascontiguousarray(img[py0:py1, px0:px1]), base, pp, s)
    return out[y0 - py0:y0 - py0 + (y1 - y0), x0 - px0:x0 - px0 + (x1 - x0)]


# --------------------------------------------------------------------------- auto-crop
def _edge_strength(profile: np.ndarray) -> np.ndarray:
    n = len(profile)
    win = max(2, n // 400)  # smal: de filmrand tussen beeld en houder is soms maar ~10 px
    cs = np.concatenate([[0.0], np.cumsum(profile)])
    i = np.arange(win, n - win)
    before = (cs[i] - cs[i - win]) / win
    after = (cs[i + win] - cs[i]) / win
    s = np.zeros(n)
    s[i] = np.abs(after - before)
    return s


def _find_bounds(profile: np.ndarray, zone: float = 0.25, min_step: float = 0.35):
    """Zoekt aan beide uiteinden van een profiel (in stops) de sterkste rand,
    meestal de overgang houder -> film.

    profile: (n, kanalen); de randsterkte is het maximum over de kanalen, zodat ook
    een overgang in kleur gevonden wordt.
    """
    n = len(profile)
    s = np.max([_edge_strength(profile[:, c]) for c in range(profile.shape[1])], axis=0)
    thr = max(min_step, 5 * float(np.median(s)))
    lo, hi = int(n * zone), int(n * (1 - zone))

    start = int(np.argmax(s[:lo])) if s[:lo].max(initial=0) > thr else 0
    end = hi + int(np.argmax(s[hi:])) if s[hi:].max(initial=0) > thr else n
    return start, end, start > 0, end < n


def auto_crop(img: np.ndarray, inset: float = 0.015) -> Crop:
    """Vindt het beeldvlak binnen filmrand / filmhouder via helderheidsprofielen.

    inset: marge t.o.v. de lange zijde, alleen aan zijden waar een rand gevonden is.
    """
    f = min(1.0, 2000 / max(img.shape[:2]))
    small = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f < 1 else img
    logimg = cv2.GaussianBlur(np.log2(small + 1e-3), (0, 0), 1.0)
    h, w = logimg.shape[:2]

    def rows_bounds(c0, c1):
        a, b = int(c0 + (c1 - c0) * 0.2), int(c0 + (c1 - c0) * 0.8)
        return _find_bounds(np.median(logimg[:, a:max(b, a + 1)], axis=1))

    def cols_bounds(r0, r1):
        a, b = int(r0 + (r1 - r0) * 0.2), int(r0 + (r1 - r0) * 0.8)
        return _find_bounds(np.median(logimg[a:max(b, a + 1), :], axis=0))

    y0, y1, _, _ = rows_bounds(0, w)
    x0, x1, hx0, hx1 = cols_bounds(y0, y1)
    y0, y1, hy0, hy1 = rows_bounds(x0, x1)  # verfijnen met gevonden kolommen

    ix = inset * max(h, w) / w
    iy = inset * max(h, w) / h
    nx0 = x0 / w + (ix if hx0 else 0)
    nx1 = x1 / w - (ix if hx1 else 0)
    ny0 = y0 / h + (iy if hy0 else 0)
    ny1 = y1 / h - (iy if hy1 else 0)
    if nx1 - nx0 < 0.4 or ny1 - ny0 < 0.4:
        return FULL_CROP
    return (float(nx0), float(ny0), float(nx1), float(ny1))
