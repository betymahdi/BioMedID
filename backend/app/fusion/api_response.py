
from math import isfinite
from typing import Any

from backend.app.fusion.service import ServiceResult


MODE_DETAILS = {
    "multimodal": {
        "api_mode": "multimodal",
        "used_modalities": ["face", "fingerprint"],
        "score_type": "fused_normalized",
    },
    "face_only": {
        "api_mode": "degraded",
        "used_modalities": ["face"],
        "score_type": "face_cosine_similarity",
    },
    "fingerprint_only": {
        "api_mode": "degraded",
        "used_modalities": ["fingerprint"],
        "score_type": "fingerprint_normalized",
    },
    "none": {
        "api_mode": "degraded",
        "used_modalities": [],
        "score_type": None,
    },
}


def build_api_response(
    result: ServiceResult,
    *,
    authorization_id: str | None = None,
) -> dict[str, Any]:
    """
    Convertit une décision E3 en dictionnaire
    compatible avec une réponse JSON FastAPI.

    La décision biométrique ne confirme jamais
    définitivement l'identité du patient.
    """

    if not isinstance(result, ServiceResult):
        raise TypeError("ServiceResult attendu")

    if result.mode not in MODE_DETAILS:
        raise ValueError("Mode biométrique inconnu")

    if result.decision not in {
        "candidate",
        "inconclusive",
    }:
        raise ValueError("Décision inconnue")

    if result.identity_status != "unconfirmed":
        raise ValueError(
            "La biométrie ne confirme pas l'identité"
        )

    for field_name in ("case_id", "gallery_id"):
        value = getattr(result, field_name)

        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"Identifiant invalide : {field_name}"
            )

    if result.score is not None:
        if (
            isinstance(result.score, bool)
            or not isinstance(result.score, (int, float))
            or not isfinite(result.score)
        ):
            raise ValueError("Score biométrique invalide")

    if result.decision == "candidate":
        if (
            not isinstance(result.candidate_id, str)
            or not result.candidate_id.strip()
        ):
            raise ValueError("Candidat manquant")

        if result.score is None:
            raise ValueError("Score du candidat manquant")

        if result.mode == "none":
            raise ValueError(
                "Candidat impossible sans modalité"
            )

        if result.reason_code is not None:
            raise ValueError(
                "Une décision candidate ne doit pas "
                "contenir de motif de rejet"
            )

    else:
        if result.candidate_id is not None:
            raise ValueError(
                "Une décision inconclusive "
                "ne doit pas proposer de candidat"
            )

        if (
            not isinstance(result.reason_code, str)
            or not result.reason_code.strip()
        ):
            raise ValueError(
                "Motif inconclusive obligatoire"
            )

    if authorization_id is not None and (
        not isinstance(authorization_id, str)
        or not authorization_id.strip()
    ):
        raise ValueError("authorization_id invalide")

    for score_name in ("face_score", "fingerprint_score", "fusion_score"):
        candidate_score = getattr(result, score_name)
        if candidate_score is not None and (
            isinstance(candidate_score, bool)
            or not isinstance(candidate_score, (int, float))
            or not isfinite(candidate_score)
        ):
            raise ValueError(f"{score_name} invalide")

    if result.decision == "inconclusive" and any(
        getattr(result, name) is not None
        for name in ("face_score", "fingerprint_score", "fusion_score")
    ):
        raise ValueError("Scores de candidat interdits sans candidat")

    if result.mode == "face_only" and (
        result.fingerprint_score is not None or result.fusion_score is not None
    ):
        raise ValueError("Scores interdits en mode face_only")
    if result.mode == "fingerprint_only" and (
        result.face_score is not None or result.fusion_score is not None
    ):
        raise ValueError("Scores interdits en mode fingerprint_only")
    if result.mode == "none" and any(
        getattr(result, name) is not None
        for name in ("face_score", "fingerprint_score", "fusion_score")
    ):
        raise ValueError("Scores interdits sans modalité")

    details = MODE_DETAILS[result.mode]

    return {
        "schema_version": "1.0",
        "case_id": result.case_id,
        "authorization_id": authorization_id,
        "gallery_id": result.gallery_id,
        "mode": details["api_mode"],
        "internal_mode": result.mode,
        "used_modalities": list(
            details["used_modalities"]
        ),
        "decision": result.decision,
        "candidate_id": result.candidate_id,
        "identity_status": "unconfirmed",
        "score": result.score,  # Champ historique : score de décision
        "face_score": result.face_score,  # Cosinus BRUT
        "fingerprint_score": result.fingerprint_score,  # Score BRUT E1
        "fusion_score": result.fusion_score,  # Score calibré fusionné
        "score_type": details["score_type"],
        "reason_code": result.reason_code,
    }
