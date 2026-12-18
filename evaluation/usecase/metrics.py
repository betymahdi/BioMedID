"""Métriques d'évaluation biométrique 1:N (§5) — FAR, FRR, EER, rang-1, rejet qualité.

Fonctions **pures** (numpy) : elles opèrent sur des scores déjà calculés, quelle
que soit la modalité ou l'espace (brut ou BioHash). Convention : score de
**similarité**, plus grand = meilleure correspondance.

Rappel honnêteté (cahier des charges §7.4) : sur petite galerie et jeux
chimériques, l'EER et la fusion sont **optimistes** ; ces métriques décrivent le
protocole, pas une performance opérationnelle.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class VerificationMetrics:
    eer: float
    eer_threshold: float
    far: np.ndarray
    frr: np.ndarray
    thresholds: np.ndarray


def far_frr_curve(genuine: np.ndarray, impostor: np.ndarray, *, n_points: int = 200) -> VerificationMetrics:
    """Courbes FAR/FRR en balayant le seuil (scores de similarité).

    FAR(t) = P(impostor >= t) ; FRR(t) = P(genuine < t).
    """
    genuine = np.asarray(genuine, dtype=float)
    impostor = np.asarray(impostor, dtype=float)
    if genuine.size == 0 or impostor.size == 0:
        raise ValueError("Scores genuine/impostor requis (non vides)")
    lo = float(min(genuine.min(), impostor.min()))
    hi = float(max(genuine.max(), impostor.max()))
    if hi == lo:
        hi = lo + 1e-6
    thresholds = np.linspace(lo, hi, n_points)
    far = np.array([np.mean(impostor >= t) for t in thresholds])
    frr = np.array([np.mean(genuine < t) for t in thresholds])
    idx = int(np.argmin(np.abs(far - frr)))
    eer = float((far[idx] + frr[idx]) / 2.0)
    return VerificationMetrics(eer=eer, eer_threshold=float(thresholds[idx]),
                               far=far, frr=frr, thresholds=thresholds)


def rank1_rate(ranked_hits: list[bool]) -> float:
    """Taux de rang-1 : fraction de requêtes dont le 1er candidat est la bonne identité."""
    if not ranked_hits:
        return float("nan")
    return float(np.mean([1.0 if h else 0.0 for h in ranked_hits]))


def quality_reject_rate(n_rejected: int, n_total: int) -> float:
    """Taux de rejet qualité = captures rejetées / captures soumises."""
    if n_total <= 0:
        return float("nan")
    return n_rejected / n_total


def far_at_threshold(impostor: np.ndarray, threshold: float) -> float:
    return float(np.mean(np.asarray(impostor, dtype=float) >= threshold))


def frr_at_threshold(genuine: np.ndarray, threshold: float) -> float:
    return float(np.mean(np.asarray(genuine, dtype=float) < threshold))
