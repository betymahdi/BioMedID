"""Tests du moteur d'empreinte FingerCode (§4.3). Images SYNTHÉTIQUES étiquetées.

Aucune donnée réelle : des réseaux de crêtes orientés simulent des « doigts »
distincts, uniquement pour vérifier l'extraction, la taille fixe, le contrôle
qualité et le pouvoir discriminant (même doigt bruité > doigt différent).
"""
from __future__ import annotations

import io

import numpy as np
import pytest

from backend.app.biometrics.fingerprint import (
    ENGINE_VERSION,
    FINGERCODE_DIM,
    TEMPLATE_FORMAT,
    FingerprintError,
    deserialize_fingercode,
    extract_fingercode,
    fingercode_from_array,
)


def synth_fingerprint(orient_deg: float, freq: float, *, phase: float = 0.0,
                      size: int = 200, noise: float = 0.0, seed: int = 0) -> np.ndarray:
    """Réseau de crêtes orienté « synthétique » dans un disque (avant-plan)."""
    yy, xx = np.mgrid[0:size, 0:size]
    th = np.deg2rad(orient_deg)
    proj = xx * np.cos(th) + yy * np.sin(th)
    ridges = 0.5 + 0.5 * np.sin(2 * np.pi * freq * proj + phase)
    cy = cx = size / 2
    r = np.hypot(xx - cx, yy - cy)
    img = np.where(r < size * 0.45, ridges, 0.5)
    if noise:
        img = img + noise * np.random.default_rng(seed).standard_normal((size, size))
    return np.clip(img, 0, 1) * 255.0


def _cos(a: np.ndarray, b: np.ndarray) -> float:
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))


# --- Extraction et format ---
def test_taille_et_format_fixes():
    t = fingercode_from_array(synth_fingerprint(30, 0.1))
    assert t.vector.shape[0] == FINGERCODE_DIM == 640
    assert len(t.template_bytes) == FINGERCODE_DIM * 4
    assert t.template_format == TEMPLATE_FORMAT
    assert t.engine_version == ENGINE_VERSION
    assert "foreground_ratio" in t.quality


def test_extraction_deterministe():
    img = synth_fingerprint(45, 0.12)
    assert fingercode_from_array(img).template_bytes == fingercode_from_array(img).template_bytes


# --- Pouvoir discriminant (même doigt bruité vs doigt différent) ---
def test_meme_doigt_plus_proche_que_doigt_different():
    finger_a = fingercode_from_array(synth_fingerprint(20, 0.10, seed=1)).vector
    finger_a_bis = fingercode_from_array(synth_fingerprint(20, 0.10, noise=0.05, seed=2)).vector
    finger_b = fingercode_from_array(synth_fingerprint(80, 0.14, seed=3)).vector
    assert _cos(finger_a, finger_a_bis) > _cos(finger_a, finger_b)


# --- Contrôle qualité ---
def test_image_uniforme_refusee():
    with pytest.raises(FingerprintError):
        fingercode_from_array(np.full((200, 200), 128.0))


def test_image_trop_petite_refusee():
    with pytest.raises(FingerprintError):
        fingercode_from_array(np.random.default_rng(0).integers(0, 255, (32, 32)).astype(float))


def test_fond_sans_empreinte_refuse():
    # Disque d'avant-plan trop petit -> ratio insuffisant.
    img = np.full((200, 200), 128.0)
    img[95:105, 95:105] = np.random.default_rng(0).integers(0, 255, (10, 10))
    with pytest.raises(FingerprintError):
        fingercode_from_array(img)


# --- Sérialisation ---
def test_deserialisation_roundtrip():
    t = fingercode_from_array(synth_fingerprint(30, 0.1))
    vec = deserialize_fingercode(t.template_bytes)
    assert np.allclose(vec, t.vector)


def test_deserialisation_mauvaise_taille():
    with pytest.raises(FingerprintError):
        deserialize_fingercode(b"\x00" * 16)


# --- Chemin octets + MIME ---
def test_extract_depuis_png_bytes():
    from PIL import Image
    arr = synth_fingerprint(30, 0.1).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="L").save(buf, format="PNG")
    t = extract_fingercode(buf.getvalue(), "image/png")
    assert t.vector.shape[0] == FINGERCODE_DIM


def test_mime_non_autorise_refuse():
    with pytest.raises(FingerprintError):
        extract_fingercode(b"x", "image/gif")
