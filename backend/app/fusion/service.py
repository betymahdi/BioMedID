
from dataclasses import dataclass
from typing import Optional
from math import isfinite

from backend.app.fusion.contracts import (
    ModalityScores,
    validate_pair,
)
from backend.app.fusion.calibration import (
    CalibrationProfile,
    normalize_scores,
)
from backend.app.fusion.orchestrator import (
    BiometricScore,
    orchestrate,
)


@dataclass(frozen=True)
class ServiceResult:
    case_id: str
    gallery_id: str
    mode: str
    decision: str
    candidate_id: Optional[str]
    identity_status: str
    reason_code: Optional[str]
    score: Optional[float]
    face_score: Optional[float] = None
    fingerprint_score: Optional[float] = None
    fusion_score: Optional[float] = None


@dataclass(frozen=True)
class ValidatedDecisionSettings:
    """Paramètres fixés sur validation, documentés et approuvés par l'équipe.

    Cet objet ne prouve pas scientifiquement la qualité de la calibration :
    validation_reference doit pointer vers le protocole et les résultats réels.
    """
    validation_reference: str
    fingerprint_profile_id: str
    fingerprint_threshold: float
    fingerprint_margin: float
    face_profile_id: Optional[str] = None
    fusion_threshold: Optional[float] = None
    fusion_margin: Optional[float] = None
    face_weight: Optional[float] = None

    def validate(self, *, multimodal: bool) -> None:
        if not isinstance(self.validation_reference, str) or not self.validation_reference.strip():
            raise ValueError("VALIDATION_REFERENCE_REQUIRED")
        if not isinstance(self.fingerprint_profile_id, str) or not self.fingerprint_profile_id.strip():
            raise ValueError("FINGERPRINT_PROFILE_ID_REQUIRED")
        for field_name in ("fingerprint_threshold", "fingerprint_margin"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not 0 <= value <= 1:
                raise ValueError(f"INVALID_VALIDATED_PARAMETER: {field_name}")
        if multimodal:
            if not isinstance(self.face_profile_id, str) or not self.face_profile_id.strip():
                raise ValueError("FACE_PROFILE_ID_REQUIRED")
            for field_name in ("fusion_threshold", "fusion_margin", "face_weight"):
                value = getattr(self, field_name)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not 0 <= value <= 1:
                    raise ValueError(f"INVALID_VALIDATED_PARAMETER: {field_name}")


def run_biometric_service(
    *,
    case_id: str,
    gallery_id: str,
    face_batch: Optional[ModalityScores] = None,
    fingerprint_batch: Optional[ModalityScores] = None,
    face_profile: Optional[CalibrationProfile] = None,
    fingerprint_profile: Optional[CalibrationProfile] = None,
    face_threshold: float = 0.6102,
    fingerprint_threshold: float = 0.70,
    fusion_threshold: float = 0.70,
    face_margin: float = 0.05,
    fingerprint_margin: float = 0.05,
    fusion_margin: float = 0.05,
    face_weight: float = 0.5,
    validated_settings: Optional[ValidatedDecisionSettings] = None,
    allow_experimental_parameters: bool = False,
) -> ServiceResult:
    """
    Point d'entrée E3 pour les décisions biométriques.

    Les scores doivent provenir d'une recherche déjà
    autorisée par la couche applicative E2/E4.

    Les profils de calibration doivent avoir été fixés
    sur des données de validation.
    """

    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("case_id obligatoire")

    if not isinstance(gallery_id, str) or not gallery_id.strip():
        raise ValueError("gallery_id obligatoire")

    # 1. Vérification des lots reçus
    for batch, expected_modality in (
        (face_batch, "face"),
        (fingerprint_batch, "fingerprint"),
    ):
        if batch is None:
            continue

        batch.validate()

        if batch.modality != expected_modality:
            raise ValueError("Modalité incorrecte")

        if batch.case_id != case_id:
            raise ValueError("CASE_MISMATCH")

        if batch.gallery_id != gallery_id:
            raise ValueError("GALLERY_ID_MISMATCH")

    if face_batch is not None and fingerprint_batch is not None:
        validate_pair(face_batch, fingerprint_batch)

    # Blocage par défaut des seuils et poids non calibres d'E1/fusion.
    # Seul le mode explicitement experimental peut employer les valeurs
    # provisoires (scores synthétiques, tests, démonstration technique).
    if type(allow_experimental_parameters) is not bool:
        raise ValueError("INVALID_EXPERIMENTAL_FLAG")
    if fingerprint_batch is not None:
        if validated_settings is None:
            if not allow_experimental_parameters:
                raise ValueError("UNVALIDATED_DECISION_PARAMETERS")
        else:
            validated_settings.validate(multimodal=face_batch is not None)
            if fingerprint_profile is None:
                raise ValueError("CALIBRATION_UNAVAILABLE: fingerprint")
            if fingerprint_profile.profile_id != validated_settings.fingerprint_profile_id:
                raise ValueError("FINGERPRINT_PROFILE_ID_MISMATCH")
            fingerprint_threshold = validated_settings.fingerprint_threshold
            fingerprint_margin = validated_settings.fingerprint_margin
            if face_batch is not None:
                if face_profile is None:
                    raise ValueError("CALIBRATION_UNAVAILABLE: face")
                if face_profile.profile_id != validated_settings.face_profile_id:
                    raise ValueError("FACE_PROFILE_ID_MISMATCH")
                fusion_threshold = validated_settings.fusion_threshold
                fusion_margin = validated_settings.fusion_margin
                face_weight = validated_settings.face_weight

    # 2. Préparation des scores faciaux bruts
    face_ranking = None
    face_normalized = None

    if face_batch is not None:
        if (
            face_batch.score_type != "cosine_similarity"
            or face_batch.higher_is_better is not True
        ):
            raise ValueError("Format facial incompatible")

        face_ranking = [
            BiometricScore(
                patient_id=subject_id,
                raw_score=score,
            )
            for subject_id, score in face_batch.scores.items()
        ]

        # La fusion exige des scores faciaux calibrés.
        if fingerprint_batch is not None and face_batch.scores:
            if face_profile is None:
                raise ValueError(
                    "CALIBRATION_UNAVAILABLE: face"
                )

            face_normalized = normalize_scores(
                face_batch,
                face_profile,
            )

    # 3. Normalisation des scores d'empreintes
    fingerprint_normalized = None

    if fingerprint_batch is not None:
        if fingerprint_profile is None:
            raise ValueError(
                "CALIBRATION_UNAVAILABLE: fingerprint"
            )

        fingerprint_normalized = normalize_scores(
            fingerprint_batch,
            fingerprint_profile,
        )

    # 4. Décision par l'orchestrateur existant
    result = orchestrate(
        face_scores=face_ranking,
        fingerprint_scores=fingerprint_normalized,
        face_calibrated_scores=face_normalized,
        face_threshold=face_threshold,
        fingerprint_threshold=fingerprint_threshold,
        face_margin=face_margin,
        fingerprint_margin=fingerprint_margin,
        fusion_threshold=fusion_threshold,
        fusion_margin=fusion_margin,
        face_weight=face_weight,
    )

    # 5. Préserver les scores BRUTS du candidat réellement proposé.
    # Pour une réponse inconclusive, il n'existe pas de candidate_id à
    # laquelle attribuer des scores : les trois valeurs restent null.
    candidate_id = result.candidate_id if result.decision == "candidate" else None
    face_candidate_score = None
    fingerprint_candidate_score = None
    fused_candidate_score = None

    if candidate_id is not None:
        if face_batch is not None and candidate_id in face_batch.scores:
            face_candidate_score = float(face_batch.scores[candidate_id])
        if fingerprint_batch is not None and candidate_id in fingerprint_batch.scores:
            fingerprint_candidate_score = float(fingerprint_batch.scores[candidate_id])
        if result.mode == "multimodal":
            fused_candidate_score = result.score

    # 6. Réponse structurée pour E4
    return ServiceResult(
        case_id=case_id,
        gallery_id=gallery_id,
        mode=result.mode,
        decision=result.decision,
        candidate_id=result.candidate_id,
        identity_status="unconfirmed",
        reason_code=result.reason_code,
        score=result.score,
        face_score=face_candidate_score,
        fingerprint_score=fingerprint_candidate_score,
        fusion_score=fused_candidate_score,
    )
