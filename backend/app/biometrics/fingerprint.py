"""Moteur d'empreinte E1 (manquant dans le v2.5) — FingerCode / banque de Gabor (§4.3).

Pipeline (type *FingerCode*, Jain et al.) :

    image d'empreinte (niveaux de gris) → contrôle qualité → point de référence
    → tessellation circulaire (bandes × secteurs) → banque de filtres de **Gabor**
    (K orientations) → vecteur de **taille fixe** (FingerCode) → (BioHash ensuite).

Le vecteur FingerCode (``FINGERCODE_DIM`` réels) est l'entrée de la projection
BioHash (:mod:`backend.app.biohash`) : on ne compare jamais les empreintes brutes,
et on ne stocke jamais l'image. Les scores par patient sont ensuite produits via
le contrat commun ``ModalityScores`` (:mod:`backend.app.fusion.contracts`).

Dépendances : ``numpy``, ``scipy`` et ``scikit-image`` uniquement (pas de
``torch``). Les filtres de Gabor viennent de ``skimage.filters.gabor``.

Limite honnête (prototype académique) : le **point de référence** est estimé par
le centroïde de l'avant-plan (et non par une détection robuste de cœur/delta via
le champ d'orientation). C'est suffisant pour une démonstration 1:N sur petite
galerie, mais ce n'est pas un extracteur de minuties de qualité forensique.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage
from skimage.filters import gabor

ENGINE_NAME = "fingercode"
ENGINE_VERSION = "1.0.0"

# Tessellation : bandes × secteurs × orientations → vecteur de taille fixe.
N_BANDS = 5
N_SECTORS = 16
N_ORIENTATIONS = 8
FINGERCODE_DIM = N_BANDS * N_SECTORS * N_ORIENTATIONS  # 5 * 16 * 8 = 640
TEMPLATE_FORMAT = f"fingercode-{FINGERCODE_DIM}-v1"

# Géométrie de la tessellation (en pixels, sur image redimensionnée).
IMAGE_SIZE = 192          # côté de l'image normalisée
INNER_RADIUS = 12         # rayon exclu autour du point de référence
BAND_WIDTH = 15           # largeur d'une bande concentrique
GABOR_FREQUENCY = 0.11    # fréquence des filtres de Gabor (≈ crêtes/vallées)

# Contrôle qualité.
MIN_IMAGE_SIDE = 64
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MIN_FOREGROUND_RATIO = 0.15   # part minimale d'avant-plan (empreinte présente)
MIN_DYNAMIC_STD = 0.02        # variance minimale (image non uniforme)

ALLOWED_MIME_TYPES = {"image/png", "image/jpeg", "image/bmp", "image/webp", "image/tiff"}


class FingerprintError(Exception):
    """Erreur de qualité/format d'empreinte (codes alignés sur E3)."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass
class FingerTemplate:
    template_bytes: bytes            # FINGERCODE_DIM float32 (= FINGERCODE_DIM*4 octets)
    engine_name: str
    engine_version: str
    template_format: str
    vector: np.ndarray = field(repr=False)
    quality: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Normalisation & segmentation
# ---------------------------------------------------------------------------
def _to_gray_array(image_bytes: bytes, mime_type: str) -> np.ndarray:
    if mime_type not in ALLOWED_MIME_TYPES:
        raise FingerprintError("INVALID_IMAGE", "Type d'image d'empreinte non autorisé")
    if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
        raise FingerprintError("INVALID_IMAGE", "Image vide ou trop volumineuse")
    from PIL import Image, UnidentifiedImageError  # import local : PIL partagé avec E3
    try:
        with Image.open(io.BytesIO(image_bytes)) as src:
            gray = np.asarray(src.convert("L"), dtype=np.float64)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise FingerprintError("INVALID_IMAGE", "Impossible de lire l'image d'empreinte") from exc
    return gray


def _normalize(gray: np.ndarray) -> np.ndarray:
    """Redimensionne (IMAGE_SIZE²) et normalise l'intensité en [0, 1]."""
    if gray.ndim != 2:
        raise FingerprintError("INVALID_IMAGE", "Image d'empreinte non monochrome")
    if min(gray.shape) < MIN_IMAGE_SIDE:
        raise FingerprintError("INVALID_IMAGE", "Résolution d'empreinte insuffisante")
    zoom = (IMAGE_SIZE / gray.shape[0], IMAGE_SIZE / gray.shape[1])
    resized = ndimage.zoom(gray, zoom, order=1)
    lo, hi = float(resized.min()), float(resized.max())
    if hi - lo < 1e-6:
        raise FingerprintError("LOW_FINGERPRINT_QUALITY", "Image d'empreinte uniforme")
    return (resized - lo) / (hi - lo)


def _foreground_mask(norm: np.ndarray) -> np.ndarray:
    """Avant-plan = zones de forte variance locale (crêtes/vallées de l'empreinte)."""
    local_mean = ndimage.uniform_filter(norm, size=16)
    local_sqmean = ndimage.uniform_filter(norm**2, size=16)
    local_var = np.clip(local_sqmean - local_mean**2, 0, None)
    return local_var > (0.5 * local_var.mean())


def _quality_control(norm: np.ndarray, mask: np.ndarray) -> dict:
    foreground_ratio = float(mask.mean())
    dynamic_std = float(norm[mask].std()) if mask.any() else 0.0
    if foreground_ratio < MIN_FOREGROUND_RATIO:
        raise FingerprintError("LOW_FINGERPRINT_QUALITY", "Empreinte trop faible ou absente")
    if dynamic_std < MIN_DYNAMIC_STD:
        raise FingerprintError("LOW_FINGERPRINT_QUALITY", "Contraste d'empreinte insuffisant")
    return {"foreground_ratio": foreground_ratio, "dynamic_std": dynamic_std}


def _reference_point(mask: np.ndarray) -> tuple[float, float]:
    """Point de référence = centroïde de l'avant-plan (simplification documentée)."""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return IMAGE_SIZE / 2.0, IMAGE_SIZE / 2.0
    return float(ys.mean()), float(xs.mean())


# ---------------------------------------------------------------------------
# Banque de Gabor + tessellation → FingerCode
# ---------------------------------------------------------------------------
def _gabor_magnitudes(norm: np.ndarray) -> list[np.ndarray]:
    """Magnitude de la réponse de Gabor pour K orientations régulièrement réparties."""
    mags = []
    for k in range(N_ORIENTATIONS):
        theta = np.pi * k / N_ORIENTATIONS
        real, imag = gabor(norm, frequency=GABOR_FREQUENCY, theta=theta)
        mags.append(np.sqrt(real.astype(np.float64) ** 2 + imag.astype(np.float64) ** 2))
    return mags


def _tessellation_labels(cy: float, cx: float) -> tuple[np.ndarray, np.ndarray]:
    """Étiquette chaque pixel par (bande, secteur) autour du point de référence."""
    yy, xx = np.mgrid[0:IMAGE_SIZE, 0:IMAGE_SIZE]
    dy, dx = yy - cy, xx - cx
    radius = np.hypot(dy, dx)
    angle = (np.arctan2(dy, dx) + 2 * np.pi) % (2 * np.pi)
    band = np.floor((radius - INNER_RADIUS) / BAND_WIDTH).astype(int)
    sector = np.floor(angle / (2 * np.pi / N_SECTORS)).astype(int)
    sector = np.clip(sector, 0, N_SECTORS - 1)
    valid = (band >= 0) & (band < N_BANDS)
    band = np.where(valid, band, -1)
    cell = np.where(valid, band * N_SECTORS + sector, -1)
    return cell, valid


def fingercode_from_array(gray: np.ndarray) -> FingerTemplate:
    """Extrait le FingerCode d'une image d'empreinte déjà en niveaux de gris (ndarray)."""
    norm = _normalize(np.asarray(gray, dtype=np.float64))
    mask = _foreground_mask(norm)
    quality = _quality_control(norm, mask)
    cy, cx = _reference_point(mask)
    cell, _valid = _tessellation_labels(cy, cx)
    n_cells = N_BANDS * N_SECTORS

    features = np.zeros((N_ORIENTATIONS, n_cells), dtype=np.float64)
    for k, magnitude in enumerate(_gabor_magnitudes(norm)):
        flat_cells = cell.reshape(-1)
        flat_mag = magnitude.reshape(-1)
        inside = flat_cells >= 0
        # Moyenne de l'écart absolu (AAD) de la réponse de Gabor par cellule.
        sums = np.bincount(flat_cells[inside], weights=flat_mag[inside], minlength=n_cells)
        counts = np.bincount(flat_cells[inside], minlength=n_cells)
        cell_mean = np.divide(sums, counts, out=np.zeros(n_cells), where=counts > 0)
        aad_w = np.abs(flat_mag[inside] - cell_mean[flat_cells[inside]])
        aad_sums = np.bincount(flat_cells[inside], weights=aad_w, minlength=n_cells)
        features[k] = np.divide(aad_sums, counts, out=np.zeros(n_cells), where=counts > 0)

    vector = features.reshape(-1).astype(np.float64)  # longueur FINGERCODE_DIM
    # Standardisation par gabarit (stabilité face aux variations d'intensité).
    std = vector.std()
    if std > 1e-8:
        vector = (vector - vector.mean()) / std
    vector = vector.astype(np.float32)

    if vector.shape[0] != FINGERCODE_DIM:  # garde-fou
        raise FingerprintError("INVALID_TEMPLATE", "Dimension FingerCode inattendue")

    return FingerTemplate(
        template_bytes=vector.tobytes(),
        engine_name=ENGINE_NAME,
        engine_version=ENGINE_VERSION,
        template_format=TEMPLATE_FORMAT,
        vector=vector,
        quality=quality,
    )


def extract_fingercode(image_bytes: bytes, mime_type: str) -> FingerTemplate:
    """Point d'entrée : octets d'image + type MIME → FingerCode (vecteur fixe)."""
    gray = _to_gray_array(image_bytes, mime_type)
    return fingercode_from_array(gray)


def deserialize_fingercode(template_bytes: bytes) -> np.ndarray:
    """Relit un FingerCode sérialisé (FINGERCODE_DIM float32)."""
    expected = FINGERCODE_DIM * 4
    if len(template_bytes) != expected:
        raise FingerprintError("TEMPLATE_VERSION_MISMATCH", "Taille du FingerCode incompatible")
    vec = np.frombuffer(template_bytes, dtype="<f4").copy()
    if not np.isfinite(vec).all():
        raise FingerprintError("INVALID_TEMPLATE", "FingerCode contenant des valeurs invalides")
    return vec
