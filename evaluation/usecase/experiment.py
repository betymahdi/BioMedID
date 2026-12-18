"""Protocole d'expériences 1:N (§5) : visage seul / empreinte seule / fusion,
avec et sans BioHash, clé légitime / mauvaise clé / clé compromise.

Opère sur des **vecteurs de features déjà extraits** (embedding visage 512-d ou
FingerCode 640-d), fournis par :mod:`evaluation.run_usecase_eval` à partir des
vraies données (LFW + FVC2002) ou, pour les tests unitaires, de petits vecteurs
**synthétiques étiquetés**. On ne fabrique jamais de score : les scores viennent
des comparaisons réelles entre vecteurs.
"""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

from backend.app.biohash.core import BioHashProjector, hamming_similarity

Vector = np.ndarray
Projector = Callable[[Vector], bytes] | None


def cosine(a: Vector, b: Vector) -> float:
    a = np.asarray(a, dtype=float).reshape(-1)
    b = np.asarray(b, dtype=float).reshape(-1)
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    return float(a @ b / denom) if denom > 0 else 0.0


def make_biohash_projector(key: bytes, *, modality: str, input_dim: int, n_bits: int) -> Callable[[Vector], bytes]:
    proj = BioHashProjector.from_key(key, modality=modality, input_dim=input_dim, n_bits=n_bits)
    return proj.project


def score_queries(
    enroll: dict[str, list[Vector]],
    queries: list[tuple[str, Vector]],
    *,
    project_query: Projector = None,
    project_gallery: Projector = None,
    n_bits: int = 256,
) -> list[tuple[str, dict[str, float]]]:
    """Pour chaque requête, score vs chaque identité de la galerie.

    Le score d'une identité = **meilleur** score parmi ses gabarits d'enrôlement.
    ``project_query != project_gallery`` modélise la **mauvaise clé** (codes
    incomparables).
    """
    if (project_query is None) != (project_gallery is None):
        raise ValueError("Fournir les deux projecteurs ou aucun")
    gallery = {gid: [project_gallery(t) for t in ts] for gid, ts in enroll.items()} if project_gallery else enroll
    scored = []
    for true_id, qvec in queries:
        if project_query:
            query = project_query(qvec)
            scores = {gid: max(hamming_similarity(query, t, n_bits=n_bits) for t in ts)
                      for gid, ts in gallery.items()}
        else:
            scores = {gid: max(cosine(qvec, t) for t in ts) for gid, ts in gallery.items()}
        scored.append((true_id, scores))
    return scored


def pair_probes(faces, fingers):
    """Apparie les k-ièmes captures valides de chaque identité chimérique."""
    from collections import defaultdict, deque

    queues = defaultdict(deque)
    for subject, scores in fingers:
        queues[subject].append(scores)
    left, right = [], []
    for subject, scores in faces:
        if queues[subject]:
            left.append((subject, scores))
            right.append((subject, queues[subject].popleft()))
    return left, right


def genuine_impostor_rank1(scored: list[tuple[str, dict[str, float]]]):
    """Extrait (genuine, impostor, rank1_hits) d'un ensemble de requêtes scorées.

    Les requêtes dont l'identité n'est **pas** dans la galerie (personnes non
    enrôlées) ne produisent pas de score genuine ; elles servent aux impostors et
    au cas « non concluant ».
    """
    genuine: list[float] = []
    impostor: list[float] = []
    rank1_hits: list[bool] = []
    for true_id, per_id in scored:
        for gid, score in per_id.items():
            if gid == true_id:
                genuine.append(score)
            else:
                impostor.append(score)
        if true_id in per_id:  # requête d'un sujet enrôlé : évaluer le rang-1
            others = (score for gid, score in per_id.items() if gid != true_id)
            rank1_hits.append(per_id[true_id] > max(others, default=-np.inf))
    return np.array(genuine), np.array(impostor), rank1_hits


def fuse_scored(
    scored_face: list[tuple[str, dict[str, float]]],
    scored_finger: list[tuple[str, dict[str, float]]],
    *, face_weight: float = 0.5,
) -> list[tuple[str, dict[str, float]]]:
    """Fusion au niveau des scores (somme pondérée) sur les identités communes.

    Les deux listes doivent être **alignées par requête** (même sujet, même ordre).
    """
    if len(scored_face) != len(scored_finger):
        raise ValueError("Listes de scores non alignées (visage vs empreinte)")
    fused: list[tuple[str, dict[str, float]]] = []
    fw, gw = face_weight, 1.0 - face_weight
    for (tid_f, face), (tid_g, finger) in zip(scored_face, scored_finger, strict=True):
        if tid_f != tid_g:
            raise ValueError("Requêtes non appariées entre modalités")
        common = set(face) & set(finger)
        fused.append((tid_f, {gid: fw * face[gid] + gw * finger[gid] for gid in common}))
    return fused
