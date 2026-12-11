
from math import isfinite

from backend.app.fusion.contracts import ModalityScores
from backend.app.biometrics.face import (
    ENGINE_NAME,
    ENGINE_VERSION,
)


def build_face_scores_contract(
    case_id: str,
    gallery_id: str,
    ranking,
) -> ModalityScores:
    """
    Convertit les résultats faciaux 1:N
    vers le contrat commun E1/E3/E4.
    """

    scores = {}

    for item in ranking:
        subject_id = item.patient_id
        score = float(item.raw_score)

        if not subject_id or subject_id in scores:
            raise ValueError(
                "Identifiant patient invalide ou dupliqué"
            )

        if (
            item.engine_version != ENGINE_VERSION
            or item.higher_is_better is not True
        ):
            raise ValueError(
                "Métadonnées du score incompatibles"
            )

        if not isfinite(score) or not -1 <= score <= 1:
            raise ValueError("Score facial invalide")

        scores[subject_id] = score

    result = ModalityScores(
        case_id=case_id,
        gallery_id=gallery_id,
        modality="face",
        engine_name=ENGINE_NAME,
        engine_version=ENGINE_VERSION,
        score_type="cosine_similarity",
        higher_is_better=True,
        scores=scores,
    )

    result.validate()
    return result
