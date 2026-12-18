"""Tests du HARNAIS d'évaluation (§5) sur vecteurs SYNTHÉTIQUES étiquetés.

But : prouver que les calculs de métriques et le protocole d'expériences sont
corrects — **pas** produire une mesure réelle (celle-ci exige LFW + FVC2002 +
FaceNet, voir docs/results/README.md). Les nombres ci-dessous sont synthétiques.
"""
from __future__ import annotations

import numpy as np

from evaluation.usecase.experiment import (
    fuse_scored,
    genuine_impostor_rank1,
    make_biohash_projector,
    score_queries,
)
from evaluation.usecase.metrics import (
    far_frr_curve,
    quality_reject_rate,
    rank1_rate,
)

N_BITS = 256


def _identity(dim, seed):
    v = np.random.default_rng(seed).standard_normal(dim)
    return v / np.linalg.norm(v)


def _noisy(base, dim, seed, sigma=0.05):
    v = base + sigma * np.random.default_rng(seed).standard_normal(dim)
    return v / np.linalg.norm(v)


def _dataset(dim, n_ids=8):
    enroll, queries = {}, []
    for i in range(n_ids):
        base = _identity(dim, i)
        pid = f"ID_{i}"
        enroll[pid] = [_noisy(base, dim, 1000 + i), _noisy(base, dim, 2000 + i)]
        queries.append((pid, _noisy(base, dim, 3000 + i)))
    return enroll, queries


# --- Métriques pures ---
def test_far_frr_eer_separables():
    genuine = np.array([0.9, 0.85, 0.95, 0.88])
    impostor = np.array([0.2, 0.1, 0.3, 0.25])
    m = far_frr_curve(genuine, impostor)
    assert m.eer < 0.05  # bien séparés -> EER ~ 0
    assert m.far.shape == m.frr.shape == m.thresholds.shape


def test_rank1_et_rejet_qualite():
    assert rank1_rate([True, True, False, True]) == 0.75
    assert quality_reject_rate(3, 12) == 0.25


# --- Protocole BioHash : clé légitime vs mauvaise clé ---
def test_biohash_cle_legitime_discrimine():
    enroll, queries = _dataset(512)
    proj = make_biohash_projector(b"K" * 32, modality="face", input_dim=512, n_bits=N_BITS)
    scored = score_queries(enroll, queries, project_query=proj, project_gallery=proj, n_bits=N_BITS)
    genuine, impostor, hits = genuine_impostor_rank1(scored)
    assert rank1_rate(hits) == 1.0                 # chaque requête retrouve son identité
    assert genuine.mean() > impostor.mean() + 0.1  # genuine nettement > impostor
    assert far_frr_curve(genuine, impostor).eer < 0.3


def test_biohash_mauvaise_cle_effondre_la_reconnaissance():
    enroll, queries = _dataset(512)
    good = make_biohash_projector(b"K" * 32, modality="face", input_dim=512, n_bits=N_BITS)
    wrong = make_biohash_projector(b"Z" * 32, modality="face", input_dim=512, n_bits=N_BITS)
    # Galerie chiffrée avec la bonne clé, requête avec une mauvaise clé.
    scored = score_queries(enroll, queries, project_query=wrong, project_gallery=good, n_bits=N_BITS)
    genuine, _impostor, hits = genuine_impostor_rank1(scored)
    # Codes incomparables -> genuine ~ impostor ~ 0.5, reconnaissance effondrée.
    assert abs(genuine.mean() - 0.5) < 0.1
    assert rank1_rate(hits) < 0.6


def test_fusion_combine_les_modalites():
    enroll_f, queries_f = _dataset(512)
    # Seconde modalité « empreinte » synthétique (640-d) appariée au même sujet.
    enroll_g = {pid: [np.resize(t, 640) for t in tpls] for pid, tpls in enroll_f.items()}
    queries_g = [(pid, np.resize(v, 640)) for pid, v in queries_f]
    pf = make_biohash_projector(b"K" * 32, modality="face", input_dim=512, n_bits=N_BITS)
    pg = make_biohash_projector(b"K" * 32, modality="fingerprint", input_dim=640, n_bits=N_BITS)
    sf = score_queries(enroll_f, queries_f, project_query=pf, project_gallery=pf, n_bits=N_BITS)
    sg = score_queries(enroll_g, queries_g, project_query=pg, project_gallery=pg, n_bits=N_BITS)
    fused = fuse_scored(sf, sg, face_weight=0.5)
    _g, _i, hits = genuine_impostor_rank1(fused)
    assert rank1_rate(hits) == 1.0


def test_protocole_complet_sur_vecteurs_synthetiques(tmp_path, monkeypatch):
    import csv

    from evaluation import run_usecase_eval as runner

    rng = np.random.default_rng(43)
    data = {}
    for name, dim, subjects in [("face", 512, "ABCD"), ("fingerprint", 640, "CBA")]:
        enroll = {subject: [rng.normal(size=dim)] for subject in subjects}
        probes = [(subject, enroll[subject][0]) for subject in subjects]
        if name == "face":
            probes.append(("B", rng.normal(size=dim)))
        data[name] = {"enroll": enroll, "queries": probes, "quality": (1, 10)}
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"identities": [{}]}')
    monkeypatch.setattr(runner, "_MANIFEST", manifest)
    monkeypatch.setattr(runner, "_RESULTS", tmp_path)
    monkeypatch.setattr(runner, "_extract_features", lambda _: data)
    monkeypatch.setattr(runner, "_maybe_plot", lambda _: None)
    assert runner._run(42, 128) == 0
    output = tmp_path / "usecase_metrics.csv"
    with output.open() as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 12
    assert all(row["gallery_size"] == ("4" if row["modality"] == "face" else "3") for row in rows)
    assert all(row["rank1"] == "1.0" for row in rows
               if row["modality"] == "fusion" and row["key_scenario"] != "wrong_key")
    fingerprint = next(r for r in rows if r["experiment"] == "fingerprint_on_legit")
    assert (fingerprint["degraded_correct"], fingerprint["degraded_inconclusive"]) == ("1.0", "0.0")
    previous = output.read_bytes()
    manifest.unlink()
    assert runner._run(42, 128) == 2
    assert output.read_bytes() == previous
