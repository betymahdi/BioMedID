
from dataclasses import dataclass
from math import isfinite
from typing import Mapping, Optional


@dataclass(frozen=True)
class FusionDecision:
    candidate_id: Optional[str]
    decision: str
    identity_status: str
    fused_score: Optional[float]
    second_score: Optional[float]
    margin: Optional[float]
    reason_code: Optional[str]


def fuse_scores(
    face_scores: Mapping[str, float],
    fingerprint_scores: Mapping[str, float],
    face_weight: float = 0.5,
    similarity_threshold: float = 0.70,
    ambiguity_margin: float = 0.05,
) -> FusionDecision:
    """
    Fusion expérimentale de scores biométriques calibrés.

    Entrées :
    - face_scores : {patient_id: score_calibre}
    - fingerprint_scores : {patient_id: score_calibre}

    Conditions :
    - Les scores sont déjà calibrés entre 0 et 1.
    - Un score élevé signifie une meilleure correspondance.
    - Les deux modalités concernent les mêmes patients.
    - Les identités classées premières doivent être identiques.

    Les seuils et poids sont expérimentaux.
    """

    if not isfinite(face_weight) or not 0 <= face_weight <= 1:
        raise ValueError("Poids facial invalide")

    if (
        not isfinite(similarity_threshold)
        or not 0 <= similarity_threshold <= 1
    ):
        raise ValueError("Seuil de fusion invalide")

    if (
        not isfinite(ambiguity_margin)
        or not 0 <= ambiguity_margin <= 1
    ):
        raise ValueError("Marge d'ambiguïté invalide")

    def inconclusive(reason_code, score=None, second=None, margin=None):
        return FusionDecision(
            candidate_id=None,
            decision="inconclusive",
            identity_status="unconfirmed",
            fused_score=score,
            second_score=second,
            margin=margin,
            reason_code=reason_code,
        )

    # 1. Les deux modalités sont nécessaires dans cette version.
    if not face_scores or not fingerprint_scores:
        return inconclusive("MISSING_MODALITY")

    # 2. Vérifier les identifiants communs.
    if set(face_scores) != set(fingerprint_scores):
        return inconclusive("GALLERY_MISMATCH")

    # 3. Vérifier les scores fournis.
    for scores in (face_scores, fingerprint_scores):
        for subject_id, score in scores.items():
            if not isinstance(subject_id, str) or not subject_id:
                raise ValueError("Identifiant patient invalide")

            if (
                not isinstance(score, (int, float))
                or not isfinite(score)
                or not 0 <= score <= 1
            ):
                raise ValueError("Score calibré invalide")

    # 4. Vérifier l'accord entre les deux modalités.
    face_best = max(face_scores, key=face_scores.get)
    fingerprint_best = max(
        fingerprint_scores,
        key=fingerprint_scores.get,
    )

    if face_best != fingerprint_best:
        return inconclusive("MODALITY_DISAGREEMENT")

    # 5. Fusion pondérée.
    fingerprint_weight = 1.0 - face_weight

    fused_scores = {}

    for subject_id in face_scores:
        fused_scores[subject_id] = (
            face_weight * face_scores[subject_id]
            + fingerprint_weight * fingerprint_scores[subject_id]
        )

    # 6. Classement des candidats.
    ranking = sorted(
        fused_scores.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    best_id, best_score = ranking[0]

    second_score = (
        ranking[1][1]
        if len(ranking) > 1
        else None
    )

    margin = (
        best_score - second_score
        if second_score is not None
        else None
    )

    # 7. Rejeter les scores insuffisants.
    if best_score < similarity_threshold:
        return inconclusive(
            "NO_MATCH",
            best_score,
            second_score,
            margin,
        )

    # 8. Rejeter les candidats ambigus.
    if margin is not None and margin < ambiguity_margin:
        return inconclusive(
            "AMBIGUOUS_MATCH",
            best_score,
            second_score,
            margin,
        )

    # 9. Proposer une identité, jamais la confirmer.
    return FusionDecision(
        candidate_id=best_id,
        decision="candidate",
        identity_status="unconfirmed",
        fused_score=best_score,
        second_score=second_score,
        margin=margin,
        reason_code=None,
    )
