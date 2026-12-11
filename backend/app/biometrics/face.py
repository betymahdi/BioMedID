
import io
from dataclasses import dataclass
from typing import Optional

import numpy as np
import torch
import torch.nn.functional as F

from PIL import Image, ImageOps, UnidentifiedImageError
from facenet_pytorch import MTCNN, InceptionResnetV1


ENGINE_NAME = "facenet-pytorch"
ENGINE_VERSION = "2.6.0"
MODEL_NAME = "InceptionResnetV1-VGGFace2"
TEMPLATE_FORMAT = "float32-l2-512-v1"

EMBEDDING_SIZE = 512
MIN_IMAGE_SIZE = 80
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MIN_DETECTION_CONFIDENCE = 0.90

ALLOWED_MIME_TYPES = {
    "image/png",
    "image/jpeg",
    "image/webp",
}


class FaceError(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


@dataclass
class FaceTemplate:
    template_bytes: bytes
    engine_name: str
    engine_version: str
    template_format: str
    quality: dict


@dataclass
class FaceScore:
    patient_id: str
    raw_score: float
    higher_is_better: bool
    engine_version: str


def deserialize_template(template_bytes):
    expected_size = EMBEDDING_SIZE * 4

    if len(template_bytes) != expected_size:
        raise FaceError(
            "TEMPLATE_VERSION_MISMATCH",
            "Taille du gabarit incompatible"
        )

    embedding_array = np.frombuffer(
        template_bytes,
        dtype="<f4"
    ).copy()

    if not np.isfinite(embedding_array).all():
        raise FaceError(
            "INVALID_TEMPLATE",
            "Gabarit contenant des valeurs invalides"
        )

    embedding = torch.from_numpy(embedding_array)

    norm = torch.linalg.vector_norm(embedding).item()

    if norm < 1e-8 or abs(norm - 1.0) > 0.01:
        raise FaceError(
            "INVALID_TEMPLATE",
            "Gabarit non normalisé"
        )

    return embedding


def compare_templates(
    query_template_bytes,
    reference_template_bytes
):
    query_embedding = deserialize_template(
        query_template_bytes
    )

    reference_embedding = deserialize_template(
        reference_template_bytes
    )

    similarity = F.cosine_similarity(
        query_embedding.unsqueeze(0),
        reference_embedding.unsqueeze(0)
    ).item()

    return float(similarity)


def search_gallery(
    query_template_bytes,
    active_references
):
    # Valider la requête même si la galerie est vide.
    deserialize_template(query_template_bytes)

    if active_references is None:
        raise FaceError(
            "INVALID_GALLERY",
            "Galerie de références absente"
        )

    scores = []
    active_ids = set()

    for reference in active_references:
        if not isinstance(reference, dict):
            raise FaceError(
                "INVALID_GALLERY",
                "Référence de galerie mal formée"
            )

        status = reference.get("status")
        if status not in {"active", "suspended", "revoked"}:
            raise FaceError(
                "INVALID_GALLERY",
                "Statut de référence invalide"
            )

        # Les versions inactives ne sont pas comparées.
        if status != "active":
            continue

        subject_id = reference.get("patient_id")
        if not isinstance(subject_id, str) or not subject_id.strip():
            raise FaceError(
                "INVALID_GALLERY",
                "Identifiant patient invalide"
            )

        if subject_id in active_ids:
            raise FaceError(
                "INVALID_GALLERY",
                "Deux références faciales actives pour le même patient"
            )
        active_ids.add(subject_id)

        if reference.get("template_format") != TEMPLATE_FORMAT:
            raise FaceError(
                "TEMPLATE_VERSION_MISMATCH",
                "Format de référence incompatible"
            )

        if reference.get("engine_version") != ENGINE_VERSION:
            raise FaceError(
                "TEMPLATE_VERSION_MISMATCH",
                "Version du moteur incompatible"
            )

        template_bytes = reference.get("template_bytes")
        if not isinstance(template_bytes, bytes):
            raise FaceError(
                "INVALID_TEMPLATE",
                "Gabarit de référence manquant ou invalide"
            )

        similarity = compare_templates(
            query_template_bytes,
            template_bytes
        )

        if not np.isfinite(similarity) or not -1.00001 <= similarity <= 1.00001:
            raise FaceError(
                "INVALID_SCORE",
                "Score de similarité non valide"
            )

        # Arrondis flottants : le cosinus peut dépasser 1 de quelques ulps.
        similarity = max(-1.0, min(1.0, similarity))

        scores.append(
            FaceScore(
                patient_id=subject_id,
                raw_score=similarity,
                higher_is_better=True,
                engine_version=ENGINE_VERSION
            )
        )

    scores.sort(
        key=lambda item: item.raw_score,
        reverse=True
    )
    return scores


class FaceEngine:
    def __init__(self, device=None):
        if device is None:
            device = (
                "cuda"
                if torch.cuda.is_available()
                else "cpu"
            )

        self.device = torch.device(device)

        self.detector = MTCNN(
            image_size=160,
            margin=0,
            keep_all=False,
            device=self.device
        )

        self.recognizer = InceptionResnetV1(
            pretrained="vggface2"
        ).eval().to(self.device)

    def extract_template(
        self,
        image_bytes,
        mime_type
    ):
        if mime_type not in ALLOWED_MIME_TYPES:
            raise FaceError(
                "INVALID_IMAGE",
                "Type d'image non autorisé"
            )

        if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
            raise FaceError(
                "INVALID_IMAGE",
                "Image vide ou trop volumineuse"
            )

        try:
            with Image.open(io.BytesIO(image_bytes)) as source:
                detected_format = source.format

                image = ImageOps.exif_transpose(
                    source
                ).convert("RGB")

        except (UnidentifiedImageError, OSError, ValueError):
            raise FaceError(
                "INVALID_IMAGE",
                "Impossible de lire l'image"
            )

        expected_formats = {
            "image/png": {"PNG"},
            "image/jpeg": {"JPEG"},
            "image/webp": {"WEBP"},
        }

        if detected_format not in expected_formats[mime_type]:
            raise FaceError(
                "INVALID_IMAGE",
                "Format réel incompatible avec le type MIME"
            )

        width, height = image.size

        if min(width, height) < MIN_IMAGE_SIZE:
            raise FaceError(
                "INVALID_IMAGE",
                "Résolution insuffisante"
            )

        boxes, confidences = self.detector.detect(image)

        if boxes is None or len(boxes) == 0:
            raise FaceError(
                "NO_FACE",
                "Aucun visage détecté"
            )

        if len(boxes) != 1:
            raise FaceError(
                "MULTIPLE_FACES",
                "Plusieurs visages détectés"
            )

        confidence = float(confidences[0])

        if confidence < MIN_DETECTION_CONFIDENCE:
            raise FaceError(
                "LOW_FACE_QUALITY",
                "Détection faciale peu fiable"
            )

        # Réutilise la détection déjà obtenue ; ne lance pas MTCNN une deuxième fois.
        face_tensor = self.detector.extract(
            image,
            boxes,
            save_path=None,
        )

        if face_tensor is None:
            raise FaceError(
                "NO_FACE",
                "Alignement du visage impossible"
            )

        with torch.inference_mode():
            embedding = self.recognizer(
                face_tensor.unsqueeze(0).to(self.device)
            )

            embedding = F.normalize(
                embedding, dim=1
            )

        embedding_array = (
            embedding.squeeze(0)
            .cpu()
            .numpy()
            .astype("<f4")
        )

        return FaceTemplate(
            template_bytes=embedding_array.tobytes(),
            engine_name=ENGINE_NAME,
            engine_version=ENGINE_VERSION,
            template_format=TEMPLATE_FORMAT,
            quality={
                "image_width": width,
                "image_height": height,
                "detection_confidence": confidence
            }
        )
