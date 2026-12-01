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
    flip: bool = False                # horizontaal gespiegeld, ná het draaien (zie oriented)
    crop: Crop | None = None          # None = nog automatisch bepalen
    crop_manual: bool = False         # uitsnede zelf ingesteld (telt als bewerking bij opslaan)
    film_base: tuple[float, float, float] | None = None  # lineaire RGB van de filmbasis
    base_source: str = "auto"         # "auto", "picked" (pipet) of "copied" (van andere foto)
    auto_balance: bool = True         # per kanaal witpunt bepalen
    exposure: float = 0.0             # stops
    contrast: float = 0.0             # -1..1
    saturation: float = 0.0           # -1..1 (0 = standaard)
    chroma_nr: float = 0.0            # kleurruisonderdrukking 0..1
    # Lightroom-achtige basisregelaars, alle -1..1 (0 = neutraal)
    temperature: float = 0.0
    tint: float = 0.0
    highlights: float = 0.0
    shadows: float = 0.0
    whites: float = 0.0
    blacks: float = 0.0
    clarity: float = 0.0
    vibrance: float = 0.0
    # Kleurcorrectie zoals bij een labscanner (Frontier/Noritsu): hele stappen
    cc_c: int = 0                     # + = cyaan (minder rood)
    cc_m: int = 0                     # + = magenta (minder groen)
    cc_y: int = 0                     # + = geel (minder blauw)
    cc_b: int = 0                     # + = lichter (alle kanalen)
    # Tooncurves: punten (invoer, uitvoer) 0..1; tuples zodat kopieën (undo) los staan
    curve_rgb: tuple = ((0.0, 0.0), (1.0, 1.0))
    curve_r: tuple = ((0.0, 0.0), (1.0, 1.0))
    curve_g: tuple = ((0.0, 0.0), (1.0, 1.0))
    curve_b: tuple = ((0.0, 0.0), (1.0, 1.0))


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


def oriented(img: np.ndarray, rotation: int, flip: bool, copy: bool = True) -> np.ndarray:
    """Beeld zoals in de editor: eerst draaien, dan (optioneel) horizontaal spiegelen.
    Spiegelen ná draaien: de spiegelknop werkt dan altijd zoals je het op het scherm ziet.
    copy=False geeft een view (geen geheugen; voor het grote 1:1-beeld)."""
    k = rotation % 4
    out = np.rot90(img, k) if k else img
    if flip:
        out = out[:, ::-1]
    return np.ascontiguousarray(out) if copy and (k or flip) else out


def mirror_crop(crop: Crop, horizontal: bool = True) -> Crop:
    """Uitsnede mee spiegelen: links/rechts (horizontal) of boven/onder."""
    x0, y0, x1, y1 = crop
    return (1 - x1, y0, 1 - x0, y1) if horizontal else (x0, 1 - y1, x1, 1 - y0)


def reorient_crop(crop: Crop, rot0: int, flip0: bool, rot1: int, flip1: bool) -> Crop:
    """Uitsnede van oriëntatie (rot0, flip0) naar (rot1, flip1) omrekenen, zodat hij
    hetzelfde stuk van het negatief blijft omvatten (zie oriented)."""
    if flip0:
        crop = mirror_crop(crop, True)
    crop = rotate_crop(crop, -rot0)  # terug naar het ongedraaide beeld
    crop = rotate_crop(crop, rot1)
    return mirror_crop(crop, True) if flip1 else crop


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


# Witbalans van het positief (Temperatuur/Tint): verschuiving per kanaal in stops, zoals
# kleurfilters onder de vergroter. Waarden bij schuif ±1.
WB_TEMP_STOPS = 0.3   # rood omhoog, blauw omlaag = warmer
WB_TINT_STOPS = 0.25  # groen omlaag = magenta, omhoog = groen

# Hooglichten / Schaduwen / Witte en Zwarte kleuren: globale aanpassing van de tooncurve
# (verschuiving van de weergavewaarde bij schuif ±1, op het sterkste punt van het bereik)
TONE_SHADOWS = 0.15      # piek bij 1/3
TONE_HIGHLIGHTS = 0.15   # piek bij 2/3
TONE_BLACKS = 0.15       # werkt op het donkerste stuk; negatief = dieper zwart (afkappen)
TONE_WHITES = 0.15       # werkt op het lichtste stuk; positief = feller wit (afkappen)

# Helderheid (clarity): lokaal contrast in de middentonen
CLARITY_SIGMA = 40.0     # straal in pixels van het origineel
CLARITY_GAIN = 0.8        # positief: meer lokaal contrast
CLARITY_GAIN_NEG = 0.4    # negatief: zachter (sterker oogt als vlekkerige blur)
_CLARITY_BOX = int(round(np.sqrt(4 * CLARITY_SIGMA ** 2 + 1))) | 1  # 3x boxfilter ≈ gauss
CLARITY_PAD = 3 * (_CLARITY_BOX // 2) + 2

VIBRANCE_GAIN = 0.8      # Levendigheid: extra verzadiging voor weinig verzadigde kleuren

IDENTITY_CURVE = ((0.0, 0.0), (1.0, 1.0))
CURVE_CHANNELS = ("curve_rgb", "curve_r", "curve_g", "curve_b")
POST_EXACT = 65536       # tabelgrootte voor de export: één stap per 16-bit niveau
_CH = np.arange(3)


# Kleurcorrectie C/M/Y/B (blokjes met pijltjes): stops per stap. Een stap C/M/Y haalt
# licht weg uit één kanaal, zoals een filter; C+M+Y evenveel = alleen donkerder.
CC_STEP_STOPS = 0.05
CC_B_STEP_STOPS = 0.1
CC_RANGE = 20            # C/M/Y: -20..+20 stappen (±1 stop; 5 stappen is al een flinke correctie)
CC_B_RANGE = 30          # B: -30..+30 stappen (±3 stops)
CC_ATTRS = ("cc_c", "cc_m", "cc_y", "cc_b")


def wb_shift(s: "EditSettings") -> np.ndarray:
    """Verschuiving per kanaal (stops): Temperatuur/Tint en de kleurcorrectie C/M/Y/B.
    Gelijke verschuiving op alle kanalen = belichting (B)."""
    t, m = s.temperature, s.tint
    cmy = np.array([s.cc_c, s.cc_m, s.cc_y], np.float32) * CC_STEP_STOPS
    return (np.array([t * WB_TEMP_STOPS + 0.5 * m * WB_TINT_STOPS,
                      -m * WB_TINT_STOPS,
                      -t * WB_TEMP_STOPS + 0.5 * m * WB_TINT_STOPS], np.float32)
            - cmy + s.cc_b * CC_B_STEP_STOPS)


def tone_curve(x: np.ndarray, stops: float, exposure: float, contrast: float,
               shift=0.0) -> np.ndarray:
    """Genormaliseerde dichtheid -> weergavewaarde 0..1, zoals afdrukken op fotopapier.

    Belichting verschuift in log-ruimte (zoals langer/korter belichten onder de
    vergroter); daarna een S-curve met vast zwart (0) en wit (1).
    shift: extra verschuiving per kanaal in stops (witbalans), laatste as = kanaal.
    """
    x = np.clip(x + (exposure + np.asarray(shift, np.float32)) / stops, 0.0, 1.0)
    x = np.power(x, np.log(0.5) / np.log(PAPER_PIVOT))
    a = PAPER_CONTRAST * (1.0 + 0.6 * contrast)
    xa = np.power(x, a)
    return xa / (xa + np.power(1.0 - x, a))


def _tone_adjust(y: np.ndarray, s: "EditSettings") -> np.ndarray:
    """Hooglichten/Schaduwen/Witte/Zwarte kleuren op een oplopende reeks waarden 0..1."""
    out = (y
           + s.shadows * TONE_SHADOWS * 6.75 * y * (1 - y) ** 2
           + s.highlights * TONE_HIGHLIGHTS * 6.75 * y ** 2 * (1 - y)
           + s.blacks * TONE_BLACKS * (1 - y) ** 4
           + s.whites * TONE_WHITES * y ** 4)
    out = np.maximum.accumulate(out)  # tonen nooit omkeren
    return np.clip(out, 0.0, 1.0)


def eval_curve(points, x: np.ndarray) -> np.ndarray:
    """Monotone kubische interpolatie (PCHIP) door de curvepunten: vloeiend, zonder
    doorschieten. Links/rechts van het eerste/laatste punt: vlak."""
    pts = sorted(points)
    xp = np.array([p[0] for p in pts], np.float64)
    yp = np.array([p[1] for p in pts], np.float64)
    x = np.asarray(x, np.float64)
    n = len(xp)
    if n == 2:
        return np.clip(np.interp(x, xp, yp), 0.0, 1.0)
    h = np.maximum(np.diff(xp), 1e-6)
    d = np.diff(yp) / h
    m = np.zeros(n)
    for k in range(1, n - 1):
        if d[k - 1] * d[k] > 0:
            w1, w2 = 2 * h[k] + h[k - 1], h[k] + 2 * h[k - 1]
            m[k] = (w1 + w2) / (w1 / d[k - 1] + w2 / d[k])

    def edge(h0, h1, d0, d1):
        e = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
        if np.sign(e) != np.sign(d0):
            return 0.0
        if np.sign(d0) != np.sign(d1) and abs(e) > abs(3 * d0):
            return 3 * d0
        return e

    m[0] = edge(h[0], h[1], d[0], d[1])
    m[-1] = edge(h[-1], h[-2], d[-1], d[-2])
    xc = np.clip(x, xp[0], xp[-1])
    k = np.clip(np.searchsorted(xp, xc, side="right") - 1, 0, n - 2)
    t = (xc - xp[k]) / h[k]
    t2, t3 = t * t, t * t * t
    out = ((2 * t3 - 3 * t2 + 1) * yp[k] + (t3 - 2 * t2 + t) * h[k] * m[k]
           + (-2 * t3 + 3 * t2) * yp[k + 1] + (t3 - t2) * h[k] * m[k + 1])
    return np.clip(out, 0.0, 1.0)


def _post_identity(s: "EditSettings") -> bool:
    return (not (s.shadows or s.highlights or s.blacks or s.whites)
            and all(tuple(getattr(s, c)) == IDENTITY_CURVE for c in CURVE_CHANNELS))


def post_table(s: "EditSettings", n: int = LUT_SIZE) -> np.ndarray | None:
    """Alles na de papiercurve dat per kanaal werkt: Hooglichten/Schaduwen/Witte/Zwarte
    kleuren en de tooncurves (eerst RGB, dan per kanaal). Tabel (n, 3) over 0..1,
    of None als er niets verandert."""
    if _post_identity(s):
        return None
    y = np.linspace(0.0, 1.0, n)
    t = eval_curve(s.curve_rgb, _tone_adjust(y, s))
    return np.stack([eval_curve(getattr(s, c), t) for c in CURVE_CHANNELS[1:]], axis=1)


def _apply_post(rgb: np.ndarray, table: np.ndarray | None) -> np.ndarray:
    """Tabel (n, 3) over 0..1 toepassen. Kleine invoer (de preview-LUT): interpoleren;
    groot beeld (export): opzoeken in een tabel met één stap per 16-bit niveau —
    ~10x sneller dan np.interp en de afwijking is kleiner dan één 16-bit stap."""
    if table is None:
        return rgb
    n = len(table)
    if rgb.size <= 3 * LUT_SIZE:
        grid = np.linspace(0.0, 1.0, n)
        out = np.empty(rgb.shape, np.float32)
        for c in range(3):
            out[..., c] = np.interp(rgb[..., c], grid, table[:, c])
        return out
    rgb = np.ascontiguousarray(rgb, np.float32)
    planes = []
    for c, plane in enumerate(cv2.split(rgb)):
        idx = np.clip(plane * (n - 1) + 0.5, 0, n - 1).astype(np.uint16)
        planes.append(np.take(table[:, c].astype(np.float32), idx))
    return cv2.merge(planes)


def _box_gauss(img: np.ndarray, sigma: float) -> np.ndarray:
    """Benadering van een gaussische blur met 3x een boxfilter: snel bij grote straal
    en verschuivingsinvariant (dus naadloos in stukken te renderen)."""
    w = int(round(np.sqrt(4 * sigma * sigma + 1))) | 1
    if w < 3:
        return img
    for _ in range(3):
        img = cv2.blur(img, (w, w), borderType=cv2.BORDER_REFLECT)
    return img


def _finish(rgb: np.ndarray, s: "EditSettings", px_scale: float = 1.0) -> np.ndarray:
    """Helderheid, Levendigheid en Verzadiging (na de tooncurves). float32 in/uit."""
    # OpenCV i.p.v. numpy: bewerkingen over (H, W, 3) zijn daarmee ~10x sneller
    rgb = np.ascontiguousarray(rgb, np.float32)
    y = cv2.transform(rgb, _REC709.reshape(1, 3))
    if s.clarity:
        detail = cv2.subtract(y, _box_gauss(y, CLARITY_SIGMA / px_scale))
        m = np.clip(y, 0.0, 1.0) * 2.0 - 1.0
        mid = 1.0 - m * m                                 # vooral in de middentonen
        gain = CLARITY_GAIN if s.clarity > 0 else CLARITY_GAIN_NEG
        d = cv2.multiply(detail, mid, scale=s.clarity * gain)
        rgb = cv2.add(rgb, cv2.merge([d, d, d]))
        y = cv2.add(y, d)                                 # luma-gewichten tellen op tot 1
    sat = BASE_SATURATION * (1.0 + s.saturation)
    y3 = cv2.merge([y, y, y])
    diff = cv2.subtract(rgb, y3)                          # kleurdeel
    if s.vibrance:
        r, g, b = cv2.split(rgb)
        chroma = cv2.subtract(cv2.max(cv2.max(r, g), b), cv2.min(cv2.min(r, g), b))
        w = 1.0 - np.minimum(chroma * 2.0, 1.0)           # weinig verzadigd = meer effect
        k = sat * (1.0 + (s.vibrance * VIBRANCE_GAIN) * w)
        out = cv2.add(y3, cv2.multiply(diff, cv2.merge([k, k, k])))
    else:
        out = cv2.scaleAdd(diff, sat, y3)
    return np.clip(out, 0.0, 1.0, out=out)


def _to_uint8(rgb: np.ndarray) -> np.ndarray:
    return cv2.convertScaleAbs(rgb, alpha=255.0)  # afronden + begrenzen in één stap


def positive_pad(s: "EditSettings") -> int:
    """Marge (px) die nodig is om naadloos in stukken te renderen."""
    return (NR_PAD if s.chroma_nr > 0 else 0) + (CLARITY_PAD if s.clarity else 0)


def positive_index(img: np.ndarray, crop: Crop, base, auto_balance: bool,
                   pp: PositiveParams | None = None, chroma_nr: float = 0.0,
                   px_scale: float = 1.0):
    """Zware stap voor de preview: genormaliseerde dichtheid als LUT-index."""
    if pp is None:
        pp = positive_params(img, crop, base, auto_balance)
    x = chroma_denoise(_normalized(apply_crop(img, crop), base, pp), chroma_nr, px_scale)
    return _x_to_index(x), pp.stops


def positive_lut(stops: float, s: "EditSettings") -> np.ndarray:
    """Lichte stap voor de preview: LUT-index -> weergavewaarde, per kanaal (LUT_SIZE, 3)."""
    x = np.linspace(X_MIN, X_MAX, LUT_SIZE)[:, None]
    y = tone_curve(x, stops, s.exposure, s.contrast, wb_shift(s))
    return _apply_post(y, post_table(s)).astype(np.float32)


def _x_to_index(x: np.ndarray) -> np.ndarray:
    idx = (x - X_MIN) * ((LUT_SIZE - 1) / (X_MAX - X_MIN))
    return np.clip(idx, 0, LUT_SIZE - 1, out=idx).astype(np.uint16)


def preview_positive(idx: np.ndarray, stops: float, s: "EditSettings",
                     px_scale: float = 1.0) -> np.ndarray:
    """px_scale: zoals bij positive_index (voor de straal van Helderheid)."""
    rgb = positive_lut(stops, s)[idx, _CH]
    return _to_uint8(_finish(rgb, s, px_scale))


def preview_positive_full(c: np.ndarray, base, pp: PositiveParams, s: "EditSettings") -> np.ndarray:
    """Snelle schermversie op volle resolutie (100%-weergave): via dezelfde LUT als de
    preview. Afwijking t.o.v. de exacte export is kleiner dan één 8-bit stap."""
    x = chroma_denoise(_normalized(c, base, pp), s.chroma_nr)
    return preview_positive(_x_to_index(x), pp.stops, s)


def render_positive(c: np.ndarray, base, pp: PositiveParams, s: "EditSettings") -> np.ndarray:
    """Exacte (niet-gekwantiseerde) versie voor export: uitsnede -> sRGB float32 0..1.

    c op volle resolutie. Bij renderen in stukken positive_pad() marge meegeven (zie
    render_positive_region), anders ontstaan naden door de filters.
    """
    x = chroma_denoise(_normalized(c, base, pp), s.chroma_nr)
    rgb = tone_curve(x, pp.stops, s.exposure, s.contrast, wb_shift(s)).astype(np.float32)
    rgb = _apply_post(rgb, post_table(s, POST_EXACT))
    return _finish(rgb, s)


def render_positive_region(img: np.ndarray, x0: int, y0: int, x1: int, y1: int, base,
                           pp: PositiveParams, s: "EditSettings", fast: bool = False,
                           bounds=None):
    """render_positive voor een rechthoek uit img, met marge zodat filters naadloos zijn.

    fast=True: snelle schermversie (uint8) voor de 100%-weergave.
    bounds: (bx0, by0, bx1, by1) waarbinnen de marge mag vallen (de uitsnede), zodat de
    rand van het beeld zich gedraagt zoals bij de export. Standaard het hele img.
    """
    h, w = img.shape[:2]
    bx0, by0, bx1, by1 = bounds if bounds is not None else (0, 0, w, h)
    pad = positive_pad(s)
    px0, py0 = max(bx0, x0 - pad), max(by0, y0 - pad)
    px1, py1 = min(bx1, x1 + pad), min(by1, y1 + pad)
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
