"""Chargement de la clé secrète BioHash de l'hôpital — HORS base, HORS code (§4.1).

La clé vit **uniquement** dans une variable d'environnement (``BIOHASH_HOSPITAL_KEY``)
ou dans un fichier du dossier ``secrets/`` (ignoré par Git), jamais dans le code,
jamais en base de données. L'absence de clé est une erreur bloquante explicite.

Un seul hôpital dans ce prototype → une seule clé active. Le multi-hôpitaux
(une clé + un BioHash par hôpital) est une **perspective** (voir le rapport),
d'où le paramètre ``hospital_id`` déjà présent mais non exploité pour router
plusieurs clés.
"""
from __future__ import annotations

import base64
import hmac
import os
import pathlib
from dataclasses import dataclass

from backend.app.biohash.core import (
    BIOHASH_VERSION,
    DEFAULT_N_BITS,
    FACE_INPUT_DIM,
    BioHashProjector,
)
from backend.app.security.errors import ServiceUnavailableError

ENV_VAR = "BIOHASH_HOSPITAL_KEY"
SECRET_FILENAME = "biohash_hospital.key"  # nosec B105
MIN_KEY_BYTES = 32


class BioHashConfigError(ServiceUnavailableError):
    """Clé BioHash manquante ou invalide : le service ne peut pas démarrer."""

    code = "SERVICE_UNAVAILABLE"
    http_status = 503


def _secrets_dir() -> pathlib.Path:
    # backend/app/biohash/config.py -> racine du dépôt (3 niveaux au-dessus de app).
    return pathlib.Path(__file__).resolve().parents[3] / "secrets"


def load_hospital_key(env: dict[str, str] | None = None) -> bytes:
    """Charge la clé BioHash (base64, >= 32 octets) depuis l'env ou ``secrets/``."""
    env = dict(os.environ) if env is None else env
    raw_b64 = env.get(ENV_VAR)
    source = "environnement"
    if not raw_b64:
        key_file = _secrets_dir() / SECRET_FILENAME
        if key_file.exists():
            raw_b64 = key_file.read_text(encoding="utf-8").strip()
            source = str(key_file)
    if not raw_b64:
        raise BioHashConfigError(
            f"Clé BioHash absente : définir {ENV_VAR} ou créer secrets/{SECRET_FILENAME}"
        )
    try:
        key = base64.b64decode(raw_b64, validate=True)
    except Exception as exc:
        raise BioHashConfigError(f"{ENV_VAR} n'est pas un base64 valide ({source})") from exc
    if len(key) < MIN_KEY_BYTES:
        raise BioHashConfigError(f"Clé BioHash trop courte (>= {MIN_KEY_BYTES} octets)")
    return key


@dataclass(frozen=True)
class BioHashSettings:
    """Projecteurs BioHash par modalité, construits depuis la clé de l'hôpital."""

    hospital_id: str
    n_bits: int
    face: BioHashProjector
    fingerprint: BioHashProjector
    engine_version: str

    @classmethod
    def from_key(
        cls, key: bytes, *, hospital_id: str = "HOP_DEMO", n_bits: int = DEFAULT_N_BITS,
        fingerprint_dim: int = 640,
    ) -> BioHashSettings:
        return cls(
            hospital_id=hospital_id,
            n_bits=n_bits,
            # Identifiant de version non secret lié à la clé de projection.
            engine_version=BIOHASH_VERSION + "-" + hmac.digest(key, b"BioMed-ID/projection-version", "sha256")[:16].hex(),
            face=BioHashProjector.from_key(key, modality="face", input_dim=FACE_INPUT_DIM, n_bits=n_bits),
            fingerprint=BioHashProjector.from_key(
                key, modality="fingerprint", input_dim=fingerprint_dim, n_bits=n_bits
            ),
        )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, *, hospital_id: str = "HOP_DEMO",
                 fingerprint_dim: int = 640) -> BioHashSettings:
        return cls.from_key(load_hospital_key(env), hospital_id=hospital_id, fingerprint_dim=fingerprint_dim)

    def projector(self, modality: str) -> BioHashProjector:
        if modality == "face":
            return self.face
        if modality == "fingerprint":
            return self.fingerprint
        raise BioHashConfigError("Modalité BioHash inconnue")
