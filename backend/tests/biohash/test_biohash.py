"""Tests du module BioHash (usecase §4.1). Images/vecteurs SYNTHÉTIQUES étiquetés.

Prouve : déterminisme, auto-similarité = 1, robustesse au bruit avec la bonne
clé, **incomparabilité entre clés** (révocabilité/cloisonnement), cloisonnement
des modalités, et la recherche de galerie dans l'espace BioHash.
"""
from __future__ import annotations

import base64
import os

import numpy as np
import pytest

from backend.app.biohash.config import (
    ENV_VAR,
    BioHashConfigError,
    BioHashSettings,
    load_hospital_key,
)
from backend.app.biohash.core import (
    DEFAULT_N_BITS,
    FACE_INPUT_DIM,
    BioHashError,
    BioHashProjector,
    hamming_similarity,
    template_format,
)
from backend.app.biohash.search import search_gallery_biohash

KEY_A = b"A" * 32
KEY_B = b"B" * 32


def _rng_vec(seed: int, dim: int = FACE_INPUT_DIM) -> np.ndarray:
    """Vecteur synthétique L2-normalisé et étiqueté (déterministe)."""
    v = np.random.default_rng(seed).standard_normal(dim)
    return v / np.linalg.norm(v)


def _proj(key: bytes, dim: int = FACE_INPUT_DIM):
    return BioHashProjector.from_key(key, modality="face", input_dim=dim, n_bits=DEFAULT_N_BITS)


# --- Déterminisme et auto-similarité ---
def test_projection_deterministe():
    vec = _rng_vec(1)
    p1 = _proj(KEY_A)
    p2 = _proj(KEY_A)
    assert p1.project(vec) == p2.project(vec)


def test_auto_similarite_parfaite():
    p = _proj(KEY_A)
    code = p.project(_rng_vec(2))
    assert hamming_similarity(code, code) == 1.0


def test_code_longueur_attendue():
    p = _proj(KEY_A)
    assert len(p.project(_rng_vec(3))) == DEFAULT_N_BITS // 8


# --- Robustesse au bruit avec la BONNE clé ---
def test_meme_identite_bruitee_reste_proche():
    p = _proj(KEY_A)
    base = _rng_vec(4)
    noisy = base + 0.01 * np.random.default_rng(99).standard_normal(FACE_INPUT_DIM)
    noisy = noisy / np.linalg.norm(noisy)
    sim = hamming_similarity(p.project(base), p.project(noisy))
    assert sim > 0.80  # petite perturbation -> code très proche (>> hasard 0,5)


# --- Incomparabilité entre clés (révocabilité / cloisonnement) ---
def test_cles_differentes_non_comparables():
    base = _rng_vec(5)
    code_a = _proj(KEY_A).project(base)
    code_b = _proj(KEY_B).project(base)
    sim = hamming_similarity(code_a, code_b)
    # Même gabarit, clés différentes -> similarité au niveau du hasard (~0.5).
    assert 0.35 < sim < 0.65


def test_cloisonnement_des_modalites():
    """Face et empreinte dérivent des projections différentes de la même clé."""
    face = BioHashProjector.from_key(KEY_A, modality="face", input_dim=64, n_bits=DEFAULT_N_BITS)
    finger = BioHashProjector.from_key(KEY_A, modality="fingerprint", input_dim=64, n_bits=DEFAULT_N_BITS)
    vec = _rng_vec(6, dim=64)
    sim = hamming_similarity(face.project(vec), finger.project(vec))
    assert 0.35 < sim < 0.65


# --- Validation des entrées ---
def test_dimension_incompatible_refusee():
    p = _proj(KEY_A)
    with pytest.raises(BioHashError):
        p.project(np.zeros(FACE_INPUT_DIM - 1))


def test_valeurs_non_finies_refusees():
    p = _proj(KEY_A)
    bad = _rng_vec(7).copy()
    bad[0] = np.nan
    with pytest.raises(BioHashError):
        p.project(bad)


def test_cle_trop_courte_refusee():
    with pytest.raises(BioHashError):
        BioHashProjector.from_key(b"short", modality="face", input_dim=FACE_INPUT_DIM)


def test_n_bits_non_multiple_de_8_refuse():
    with pytest.raises(BioHashError):
        BioHashProjector.from_key(KEY_A, modality="face", input_dim=FACE_INPUT_DIM, n_bits=100)


# --- Recherche de galerie dans l'espace BioHash ---
def _gallery():
    p = _proj(KEY_A)
    fmt = template_format("face")
    enrolled = {pid: p.project(_rng_vec(seed)) for pid, seed in (("PAT_1", 10), ("PAT_2", 11), ("PAT_3", 12))}
    refs = [
        {"patient_id": pid, "status": "active", "biohash_code": code, "template_format": fmt}
        for pid, code in enrolled.items()
    ]
    return p, fmt, enrolled, refs


def test_recherche_classe_le_bon_candidat_en_tete():
    p, fmt, _enrolled, refs = _gallery()
    # Requête = PAT_2 légèrement bruité.
    query = p.project(_rng_vec(11) + 0.01 * np.random.default_rng(1).standard_normal(FACE_INPUT_DIM))
    scores = search_gallery_biohash(query, refs, expected_format=fmt)
    assert scores[0].patient_id == "PAT_2"
    assert scores[0].raw_score >= scores[1].raw_score


def test_recherche_exclut_suspendu_et_revoque():
    p, fmt, _enrolled, refs = _gallery()
    refs[0]["status"] = "suspended"
    refs[1]["status"] = "revoked"
    query = p.project(_rng_vec(10))  # PAT_1 (suspendu) -> exclu
    scores = search_gallery_biohash(query, refs, expected_format=fmt)
    assert {s.patient_id for s in scores} == {"PAT_3"}


def test_recherche_identifiant_duplique_refuse():
    p, fmt, _enrolled, refs = _gallery()
    refs.append(dict(refs[0]))  # doublon de PAT_1
    with pytest.raises(BioHashError):
        search_gallery_biohash(p.project(_rng_vec(10)), refs, expected_format=fmt)


def test_recherche_format_incompatible_refuse():
    p, fmt, _enrolled, refs = _gallery()
    refs[0]["template_format"] = "biohash-face-512-v1"
    with pytest.raises(BioHashError):
        search_gallery_biohash(p.project(_rng_vec(10)), refs, expected_format=fmt)


def test_recherche_entrees_mal_formees_refusees():
    p, fmt, _enrolled, refs = _gallery()
    good = p.project(_rng_vec(10))
    # Requête non binaire.
    with pytest.raises(BioHashError):
        search_gallery_biohash("pas-des-bytes", refs, expected_format=fmt)
    # Galerie absente.
    with pytest.raises(BioHashError):
        search_gallery_biohash(good, None, expected_format=fmt)
    # Référence non-dict.
    with pytest.raises(BioHashError):
        search_gallery_biohash(good, [["pas", "un", "dict"]], expected_format=fmt)
    # Statut invalide.
    with pytest.raises(BioHashError):
        search_gallery_biohash(good, [{"patient_id": "P", "status": "zombie",
                                       "biohash_code": good, "template_format": fmt}], expected_format=fmt)
    # Identifiant patient invalide.
    with pytest.raises(BioHashError):
        search_gallery_biohash(good, [{"patient_id": "", "status": "active",
                                       "biohash_code": good, "template_format": fmt}], expected_format=fmt)
    # Code BioHash manquant.
    with pytest.raises(BioHashError):
        search_gallery_biohash(good, [{"patient_id": "P", "status": "active",
                                       "biohash_code": None, "template_format": fmt}], expected_format=fmt)


# --- Chargement de la clé (env / fichier), jamais en base ni en code ---
def test_load_key_depuis_env():
    env = {ENV_VAR: base64.b64encode(b"x" * 32).decode()}
    assert load_hospital_key(env) == b"x" * 32


def test_load_key_absente_leve():
    with pytest.raises(BioHashConfigError):
        load_hospital_key({})


def test_load_key_trop_courte_leve():
    env = {ENV_VAR: base64.b64encode(b"short").decode()}
    with pytest.raises(BioHashConfigError):
        load_hospital_key(env)


def test_settings_from_env_construit_les_projecteurs():
    env = {ENV_VAR: base64.b64encode(os.urandom(32)).decode()}
    settings = BioHashSettings.from_env(env, hospital_id="HOP_CASA")
    assert settings.face.modality == "face"
    assert settings.fingerprint.modality == "fingerprint"
    assert settings.projector("face") is settings.face
