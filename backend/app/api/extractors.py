"""Extraction biométrique pour la couche API (capture → vecteur → qualité).

Isole l'extraction des moteurs pour que l'API reste **importable et testable
sans ``torch``** : le moteur visage (FaceNet) est chargé **paresseusement** et
n'est requis que si une image de visage est réellement soumise. L'empreinte
(FingerCode) n'a besoin que de numpy/scipy/scikit-image.

La **capture brute est effacée après usage** : seules les features (puis le
BioHash) circulent ; aucune image n'est stockée.
"""
from __future__ import annotations

import threading

import numpy as np

from backend.app.biometrics.fingerprint import (
    deserialize_fingercode,
    extract_fingercode,
)
from backend.app.security.errors import ServiceUnavailableError


class FaceEngineUnavailable(ServiceUnavailableError):
    code = "SERVICE_UNAVAILABLE"
    http_status = 503


class BiometricExtractors:
    """Fournit des vecteurs de features à partir d'octets d'image + type MIME."""

    def __init__(self, face_extractor=None):
        # face_extractor(image_bytes, mime) -> np.ndarray(512) ; None => chargé à la demande.
        self._face_extractor = face_extractor
        self._face_engine = None
        self._face_lock = threading.Lock()

    def _ensure_face_engine(self):
        if self._face_extractor is not None:
            return
        # Verrou : sous un vrai serveur, deux requêtes concurrentes (contrôle de
        # capture visage + enrôlement) peuvent déclencher le PREMIER chargement de
        # FaceNet en même temps. Sans verrou, le moteur se construisait deux fois en
        # parallèle et une requête pouvait échouer pendant que l'autre réussissait
        # (« Échec » au contrôle alors que l'enrôlement passe). On ne charge qu'une fois.
        if self._face_engine is not None:
            return
        with self._face_lock:
            if self._face_engine is not None:
                return
            try:
                from backend.app.biometrics.face import (
                    FaceEngine,  # import torch paresseux
                )
                self._face_engine = FaceEngine()
            except Exception as exc:
                raise FaceEngineUnavailable(
                    "Moteur visage indisponible (torch/facenet non installés)"
                ) from exc

    def extract_face(self, image_bytes: bytes, mime_type: str) -> np.ndarray:
        if self._face_extractor is not None:
            return np.asarray(self._face_extractor(image_bytes, mime_type), dtype=np.float32)
        self._ensure_face_engine()
        from backend.app.biometrics.face import FaceError, deserialize_template
        from backend.app.security.errors import InputValidationError
        try:
            template = self._face_engine.extract_template(image_bytes, mime_type)
        except FaceError as exc:
            err = InputValidationError("Visage inexploitable. Reprenez la capture.")
            err.reason_code = exc.code  # code sûr (pas de détail interne) pour le retour de capture
            raise err from exc
        return deserialize_template(template.template_bytes).numpy().astype(np.float32)

    def extract_fingerprint(self, image_bytes: bytes, mime_type: str) -> np.ndarray:
        template = extract_fingercode(image_bytes, mime_type)
        return deserialize_fingercode(template.template_bytes)
