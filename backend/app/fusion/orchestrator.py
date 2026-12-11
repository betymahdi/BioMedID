
from dataclasses import dataclass
from math import isfinite
from typing import Mapping, Optional, Sequence

from backend.app.biometrics.face_decision import decide_face
from backend.app.fusion.decision import fuse_scores


@dataclass(frozen=True)
class BiometricScore:
    patient_id: str
    raw_score: float


@dataclass(frozen=True)
class BiometricResult:
    mode: str
    decision: str
    candidate_id: Optional[str]
    identity_status: str
    reason_code: Optional[str]
    score: Optional[float]


def orchestrate(
    *,
    face_scores: Optional[Sequence],
    fingerprint_scores: Optional[Mapping[str, float]],
    face_threshold: float,
    fingerprint_threshold: float,
    face_margin: float = 0.05,
    fingerprint_margin: float = 0.05,
    face_calibrated_scores: Optional[Mapping[str, float]] = None,
    fusion_threshold: float = 0.70,
    fusion_margin: float = 0.05,
    face_weight: float = 0.5,
) -> BiometricResult:
    """
    Choisit le mode biométrique selon les modalités disponibles.

    face_scores :
        Scores cosinus du moteur facial, ou None si indisponible.

    fingerprint_scores :
        Scores d'empreinte déjà calibrés entre 0 et 1,
        ou None si la modalité est indisponible.

    face_calibrated_scores :
        Scores faciaux calibrés entre 0 et 1,
        obligatoires pour la fusion multimodale.

    IMPORTANT :
        None signifie "modalité indisponible".
        Une collection vide signifie "modalité exécutée,
        mais aucun candidat exploitable".
    """

    def inconclusive(mode, reason):
        return BiometricResult(
            mode=mode,
            decision="inconclusive",
            candidate_id=None,
            identity_status="unconfirmed",
            reason_code=reason,
            score=None,
        )

    def convert_result(mode, result):
        score = getattr(
            result,
            "fused_score",
            getattr(result, "face_score", None),
        )

        return BiometricResult(
            mode=mode,
            decision=result.decision,
            candidate_id=result.candidate_id,
            identity_status="unconfirmed",
            reason_code=result.reason_code,
            score=score,
        )

    def validate_fingerprint_scores(scores):
        for subject_id, score in scores.items():
            if not isinstance(subject_id, str) or not subject_id:
                raise ValueError("Identifiant patient invalide")

            if (
                not isinstance(score, (int, float))
                or not isfinite(score)
                or not 0 <= score <= 1
            ):
                raise ValueError("Score d'empreinte invalide")

    def validate_face_scores(scores):
        seen_ids = set()

        for item in scores:
            subject_id = item.patient_id
            score = item.raw_score

            if (
                not isinstance(subject_id, str)
                or not subject_id
                or subject_id in seen_ids
            ):
                raise ValueError("Identifiant facial invalide ou dupliqué")

            if (
                not isinstance(score, (int, float))
                or not isfinite(score)
                or not -1 <= score <= 1
            ):
                raise ValueError("Score facial invalide")

            seen_ids.add(subject_id)

        return seen_ids

    face_available = face_scores is not None
    fingerprint_available = fingerprint_scores is not None

    # Aucun moyen biométrique exploitable
    if not face_available and not fingerprint_available:
        return inconclusive("none", "NO_MODALITY_AVAILABLE")

    if face_available:
        face_ids = validate_face_scores(face_scores)

    if fingerprint_available:
        validate_fingerprint_scores(fingerprint_scores)

    # Mode visage seul
    if face_available and not fingerprint_available:
        result = decide_face(
            scores=face_scores,
            similarity_threshold=face_threshold,
            ambiguity_margin=face_margin,
        )

        return convert_result("face_only", result)

    # Mode empreinte seule
    if fingerprint_available and not face_available:
        fingerprint_ranking = [
            BiometricScore(
                patient_id=subject_id,
                raw_score=score,
            )
            for subject_id, score in fingerprint_scores.items()
        ]

        result = decide_face(
            scores=fingerprint_ranking,
            similarity_threshold=fingerprint_threshold,
            ambiguity_margin=fingerprint_margin,
        )

        return convert_result("fingerprint_only", result)

    # Les deux modalités ont été exécutées.
    # Un résultat vide n'autorise pas le mode dégradé.
    if not face_scores or not fingerprint_scores:
        return inconclusive("multimodal", "NO_MATCH")

    # La fusion nécessite une calibration préalable.
    if face_calibrated_scores is None:
        return inconclusive(
            "multimodal",
            "CALIBRATION_UNAVAILABLE",
        )

    if set(face_calibrated_scores) != face_ids:
        return inconclusive(
            "multimodal",
            "GALLERY_MISMATCH",
        )

    result = fuse_scores(
        face_scores=face_calibrated_scores,
        fingerprint_scores=fingerprint_scores,
        face_weight=face_weight,
        similarity_threshold=fusion_threshold,
        ambiguity_margin=fusion_margin,
    )

    return convert_result("multimodal", result)
