from dataclasses import dataclass
from math import isfinite
from typing import Optional, Sequence


@dataclass(frozen=True)
class FaceDecision:
    candidate_id: Optional[str]
    decision: str
    identity_status: str
    face_score: Optional[float]
    second_score: Optional[float]
    margin: Optional[float]
    reason_code: Optional[str]


def decide_face(
    scores: Sequence,
    similarity_threshold: float,
    ambiguity_margin: float,
) -> FaceDecision:
    """
    Décision faciale expérimentale 1:N.

    Chaque élément de scores possède :
    - patient_id
    - raw_score

    Un score élevé indique une meilleure similarité.
    """

    # Refuser NaN/infini et les paramètres hors limites.
    for value, minimum, maximum, field_name in (
        (similarity_threshold, -1.0, 1.0, "Seuil de similarité"),
        (ambiguity_margin, 0.0, 2.0, "Marge d'ambiguïté"),
    ):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not isfinite(value)
            or not minimum <= value <= maximum
        ):
            raise ValueError(f"{field_name} invalide")

    if not scores:
        return FaceDecision(
            candidate_id=None,
            decision="inconclusive",
            identity_status="unconfirmed",
            face_score=None,
            second_score=None,
            margin=None,
            reason_code="NO_MATCH",
        )

    checked_ids = set()
    for item in scores:
        subject_id = getattr(item, "patient_id", None)
        raw_score = getattr(item, "raw_score", None)

        if not isinstance(subject_id, str) or not subject_id.strip():
            raise ValueError("Identifiant patient invalide")
        if subject_id in checked_ids:
            raise ValueError("Identifiant patient dupliqué")
        checked_ids.add(subject_id)

        if (
            isinstance(raw_score, bool)
            or not isinstance(raw_score, (int, float))
            or not isfinite(raw_score)
            or not -1.0 <= raw_score <= 1.0
        ):
            raise ValueError("Score facial invalide")

    ordered_scores = sorted(
        scores,
        key=lambda item: item.raw_score,
        reverse=True,
    )

    best_candidate = ordered_scores[0]
    best_score = float(best_candidate.raw_score)

    second_score = (
        float(ordered_scores[1].raw_score)
        if len(ordered_scores) > 1
        else None
    )

    margin = (
        best_score - second_score
        if second_score is not None
        else None
    )

    # Cas 1 : similarité insuffisante
    if best_score < similarity_threshold:
        return FaceDecision(
            candidate_id=None,
            decision="inconclusive",
            identity_status="unconfirmed",
            face_score=best_score,
            second_score=second_score,
            margin=margin,
            reason_code="NO_MATCH",
        )

    # Cas 2 : candidats trop proches
    if margin is not None and margin < ambiguity_margin:
        return FaceDecision(
            candidate_id=None,
            decision="inconclusive",
            identity_status="unconfirmed",
            face_score=best_score,
            second_score=second_score,
            margin=margin,
            reason_code="AMBIGUOUS_MATCH",
        )

    # Cas 3 : proposition d'identité non confirmée
    return FaceDecision(
        candidate_id=best_candidate.patient_id,
        decision="candidate",
        identity_status="unconfirmed",
        face_score=best_score,
        second_score=second_score,
        margin=margin,
        reason_code=None,
    )
