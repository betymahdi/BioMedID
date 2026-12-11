"""Chiffrement des gabarits biométriques au repos — SEC-04, 6.4.

Chaque gabarit (visage : 512 float32 = 2048 octets ; empreinte : minuties) est
chiffré **individuellement et séparément** en AES-256-GCM :

- **nonce unique** de 12 octets (``os.urandom``) par chiffrement ;
- **AAD** liant le chiffré à ses métadonnées :
  ``patient_id|modality|template_format|engine_version|key_version``. Toute
  altération d'un de ces champs (p. ex. substitution de gabarit d'un autre
  patient — IDOR de stockage) fait échouer le déchiffrement ;
- **clé hors base et hors Git** (:mod:`backend.app.security.config`), avec
  **rotation** par ``key_version`` ;
- **erreur générique** si le tag GCM est invalide : aucun oracle.

Le gabarit n'est déchiffré que **transitoirement**, dans le parcours d'une
recherche autorisée (:mod:`backend.app.security.access`). On ne recherche jamais
sur les blobs chiffrés.
"""
from __future__ import annotations

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.app.security.config import SecuritySettings
from backend.app.security.errors import DecryptionError, InputValidationError

ALGORITHM = "AES-256-GCM"
NONCE_SIZE = 12
ALLOWED_MODALITIES = frozenset({"face", "fingerprint"})


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(value: str) -> bytes:
    return base64.b64decode(value, validate=True)


def build_template_aad(
    *,
    patient_id: str,
    modality: str,
    template_format: str,
    engine_version: str,
    key_version: str,
) -> bytes:
    """AAD canonique liant un chiffré à son identité (ordre et séparateur fixes)."""
    for name, value in (
        ("patient_id", patient_id),
        ("modality", modality),
        ("template_format", template_format),
        ("engine_version", engine_version),
        ("key_version", key_version),
    ):
        if not isinstance(value, str) or not value.strip() or "|" in value:
            raise InputValidationError(f"Champ AAD invalide : {name}")
    return f"{patient_id}|{modality}|{template_format}|{engine_version}|{key_version}".encode()


def wipe(buffer: bytearray) -> None:
    """Efface un tampon mutable « au mieux ».

    Limite honnête : Python ne garantit pas l'absence de copies résiduelles en
    mémoire (les ``bytes`` immuables ne sont pas effaçables). N'utiliser que sur
    un ``bytearray`` de gabarit déchiffré, juste après la comparaison.
    """
    for i in range(len(buffer)):
        buffer[i] = 0


class TemplateCrypto:
    """Chiffre/déchiffre les gabarits avec le trousseau de clés des paramètres."""

    def __init__(self, settings: SecuritySettings):
        self._settings = settings

    def _key(self, version: str) -> bytes:
        key = self._settings.keyring.get(version)
        if key is None:
            raise DecryptionError("Version de clé inconnue", code="UNKNOWN_KEY_VERSION")
        return key

    def encrypt_template(
        self,
        template_bytes: bytes,
        *,
        patient_id: str,
        modality: str,
        template_format: str,
        engine_version: str,
        key_version: str | None = None,
    ) -> dict:
        """Chiffre un gabarit et renvoie ``{encrypted_blob, crypto_nonce, key_version}``.

        ``encrypted_blob`` et ``crypto_nonce`` sont en base64 (stockables en base).
        """
        if not isinstance(template_bytes, (bytes, bytearray)) or len(template_bytes) == 0:
            raise InputValidationError("Gabarit vide ou non binaire")
        if modality not in ALLOWED_MODALITIES:
            raise InputValidationError("Modalité inconnue")
        version = key_version or self._settings.active_key_version
        aad = build_template_aad(
            patient_id=patient_id,
            modality=modality,
            template_format=template_format,
            engine_version=engine_version,
            key_version=version,
        )
        nonce = os.urandom(NONCE_SIZE)
        blob = AESGCM(self._key(version)).encrypt(nonce, bytes(template_bytes), aad)
        return {
            "encrypted_blob": _b64e(blob),
            "crypto_nonce": _b64e(nonce),
            "key_version": version,
        }

    def decrypt_template(
        self,
        *,
        encrypted_blob: str,
        crypto_nonce: str,
        key_version: str,
        patient_id: str,
        modality: str,
        template_format: str,
        engine_version: str,
    ) -> bytes:
        """Déchiffre un gabarit (usage transitoire). Erreur générique si invalide.

        L'AAD est recalculée depuis les métadonnées fournies : toute incohérence
        (mauvais patient_id/modality/version…) ou altération du blob/nonce lève
        :class:`DecryptionError` au lieu de livrer un gabarit.
        """
        aad = build_template_aad(
            patient_id=patient_id,
            modality=modality,
            template_format=template_format,
            engine_version=engine_version,
            key_version=key_version,
        )
        try:
            nonce = _b64d(crypto_nonce)
            blob = _b64d(encrypted_blob)
        except Exception as exc:
            raise DecryptionError("Chiffré ou nonce mal formé") from exc
        try:
            return AESGCM(self._key(key_version)).decrypt(nonce, blob, aad)
        except InvalidTag as exc:
            # Message volontairement générique : ni gabarit, ni clé, ni AAD divulgués.
            raise DecryptionError(
                "Intégrité du gabarit invalide (clé, nonce ou métadonnées incohérents)"
            ) from exc
