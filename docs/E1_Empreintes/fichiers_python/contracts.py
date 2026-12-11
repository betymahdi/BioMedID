"""Contrat de scores bruts entre E1, E3 et E4 (prototype BioMed-ID)."""
from dataclasses import dataclass
from math import isfinite
from typing import Mapping


@dataclass(frozen=True)
class ModalityScores:
    case_id: str
    gallery_id: str
    modality: str
    engine_name: str
    engine_version: str
    score_type: str
    higher_is_better: bool
    scores: Mapping[str, float]

    def validate(self) -> None:
        for field_name in (
            "case_id", "gallery_id", "engine_name", "engine_version", "score_type"
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Champ obligatoire invalide : {field_name}")

        if self.modality not in {"face", "fingerprint"}:
            raise ValueError("Modalité inconnue")
        if type(self.higher_is_better) is not bool:
            raise ValueError("higher_is_better doit être booléen")
        if not isinstance(self.scores, Mapping):
            raise ValueError("scores doit être une correspondance patient_id -> score")

        for subject_id, score in self.scores.items():
            if not isinstance(subject_id, str) or not subject_id.strip():
                raise ValueError("patient_id invalide")
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                raise ValueError(f"Score non numérique pour {subject_id}")
            if not isfinite(score):
                raise ValueError(f"Score non fini pour {subject_id}")


def validate_pair(face: ModalityScores, fingerprint: ModalityScores) -> None:
    """Vérifie que les deux scores sont comparables par identité/cas/galerie."""
    face.validate()
    fingerprint.validate()
    if face.modality != "face" or fingerprint.modality != "fingerprint":
        raise ValueError("Ordre ou noms des modalités invalides")
    if face.case_id != fingerprint.case_id:
        raise ValueError("CASE_MISMATCH")
    if face.gallery_id != fingerprint.gallery_id:
        raise ValueError("GALLERY_ID_MISMATCH")
    if set(face.scores) != set(fingerprint.scores):
        raise ValueError("PATIENT_SET_MISMATCH")
