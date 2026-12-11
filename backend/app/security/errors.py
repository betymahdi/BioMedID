"""Erreurs typées de la couche sécurité BioMed-ID (partie E2).

Chaque erreur porte un ``code`` stable (journalisable, non sensible) et un
``http_status`` indicatif qu'E4 mappe sur une réponse FastAPI
(voir :mod:`backend.app.security.deps`). La réponse client normalisée est
``{"schema_version": "1.0", "error": {"code": ..., "message": ...}}``.

Confidentialité (SEC-04, SEC-08) : aucun message ne contient de donnée
biométrique, clé, mot de passe, secret TOTP ni donnée médicale. Les messages
restent génériques (ex. ne pas distinguer « compte inconnu » de « mot de passe
invalide »).
"""
from __future__ import annotations

SCHEMA_VERSION = "1.0"


class SecurityError(Exception):
    """Base de toutes les erreurs de sécurité."""

    code: str = "SECURITY_ERROR"
    http_status: int = 400

    def __init__(self, message: str | None = None, *, code: str | None = None):
        if code is not None:
            self.code = code
        self.message = message or self.code
        super().__init__(self.message)

    def to_response(self) -> dict:
        """Corps de réponse normalisé, sans fuite d'information."""
        return {
            "schema_version": SCHEMA_VERSION,
            "error": {"code": self.code, "message": self.message},
        }


class AuthenticationError(SecurityError):
    """Identifiants invalides, session absente/expirée/falsifiée (SEC-01).

    Message volontairement générique côté client.
    """

    code = "UNAUTHORIZED"
    http_status = 401


class MfaRequiredError(SecurityError):
    """Second facteur TOTP requis mais non satisfait (SEC-01, SEC-13)."""

    code = "MFA_REQUIRED"
    http_status = 401


class AccountLockedError(SecurityError):
    """Compte temporairement verrouillé après trop d'échecs (SEC-09)."""

    code = "ACCOUNT_LOCKED"
    http_status = 429


class AuthorizationError(SecurityError):
    """Refus RBAC : rôle insuffisant pour l'action (SEC-02)."""

    code = "FORBIDDEN"
    http_status = 403


class SearchNotAuthorizedError(SecurityError):
    """Aucune autorisation médicale valide pour cette recherche (SEC-13, EF-19)."""

    code = "SEARCH_NOT_AUTHORIZED"
    http_status = 403


class AuthorizationExpiredError(SecurityError):
    """Autorisation médicale expirée (SEC-13)."""

    code = "AUTHORIZATION_EXPIRED"
    http_status = 403


class AuthorizationAlreadyUsedError(SecurityError):
    """Autorisation médicale déjà consommée (usage unique, SEC-13)."""

    code = "AUTHORIZATION_ALREADY_USED"
    http_status = 409


class ReplayError(SecurityError):
    """Nonce/horodatage rejoué ou code TOTP réutilisé (SEC-06)."""

    code = "REPLAY_DETECTED"
    http_status = 409


class LifecycleError(SecurityError):
    """État incompatible d'une référence/compte (actif/suspendu/révoqué) — SEC-11."""

    code = "INVALID_LIFECYCLE_STATE"
    http_status = 409


class InputValidationError(SecurityError):
    """Entrée mal formée : MIME/taille, schéma, champ obligatoire (SEC-09)."""

    code = "INVALID_INPUT"
    http_status = 422


class DecryptionError(SecurityError):
    """Déchiffrement AES-GCM impossible : intégrité/AAD invalide ou mauvaise clé.

    Message générique : pas d'oracle de padding/clé (SEC-04).
    """

    code = "DECRYPTION_FAILED"
    http_status = 500


class NotFoundError(SecurityError):
    """Objet inexistant (compte, autorisation, référence)."""

    code = "NOT_FOUND"
    http_status = 404


class ServiceUnavailableError(SecurityError):
    """Service indisponible : mauvaise configuration des secrets, etc. (SEC-13)."""

    code = "SERVICE_UNAVAILABLE"
    http_status = 503
