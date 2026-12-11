"""Normalisation affine expérimentale, pas une probabilité de correspondance."""
from dataclasses import dataclass
from math import isfinite
from typing import Mapping

from backend.app.fusion.contracts import ModalityScores


@dataclass(frozen=True)
class CalibrationProfile:
    modality: str
    engine_name: str
    engine_version: str
    score_type: str
    higher_is_better: bool
    raw_low: float
    raw_high: float
    profile_id: str

    def validate(self) -> None:
        if self.modality not in {"face", "fingerprint"}:
            raise ValueError("Modalité du profil invalide")
        for field_name in ("engine_name", "engine_version", "score_type", "profile_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Champ du profil invalide : {field_name}")
        if type(self.higher_is_better) is not bool:
            raise ValueError("Orientation du profil invalide")
        if not (isfinite(self.raw_low) and isfinite(self.raw_high)):
            raise ValueError("Bornes de normalisation non finies")
        if self.raw_low >= self.raw_high:
            raise ValueError("raw_low doit être inférieur à raw_high")


def normalize_scores(
    batch: ModalityScores,
    profile: CalibrationProfile,
) -> dict[str, float]:
    """Transforme les scores bruts en valeurs [0,1] via un profil validé.

    IMPORTANT : sortie != probabilité d'identité. Définir les bornes et
    seuils sur validation uniquement, puis figer le profil avant le test.
    """
    batch.validate()
    profile.validate()
    for field_name in (
        "modality", "engine_name", "engine_version", "score_type", "higher_is_better"
    ):
        if getattr(batch, field_name) != getattr(profile, field_name):
            raise ValueError(f"CALIBRATION_PROFILE_MISMATCH: {field_name}")

    span = profile.raw_high - profile.raw_low
    normalized = {}
    for subject_id, raw_score in batch.scores.items():
        value = (raw_score - profile.raw_low) / span
        value = min(1.0, max(0.0, value))
        normalized[subject_id] = value if profile.higher_is_better else 1.0 - value
    return normalized
