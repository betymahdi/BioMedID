"""Chargement des secrets et paramètres de sécurité depuis l'environnement — SEC-04.

Principe (6.3) : **aucune clé ni secret dans le code ou dans Git**. Tout le
matériel cryptographique provient de variables d'environnement (voir
``.env.example``). La base SQLite ne stocke jamais ces clés. L'absence d'un
secret obligatoire est une erreur bloquante et explicite : on refuse de démarrer
plutôt que d'utiliser une valeur par défaut connue.

Variables :

- ``APP_MASTER_KEY``         : base64 de 32 octets — clé AES-256-GCM des gabarits
                               (version active ``v1``). **Obligatoire.**
- ``APP_MASTER_KEY_V2`` …    : versions supplémentaires pour la rotation (facultatif).
- ``APP_MASTER_KEY_ACTIVE``  : version utilisée pour les nouveaux chiffrements (déf. ``v1``).
- ``AUDIT_HMAC_KEY``         : base64 >= 32 octets — clé HMAC du chaînage d'audit. **Obligatoire.**
- ``SESSION_SECRET``         : base64 >= 32 octets — secret HMAC des jetons de session. **Obligatoire.**
- Durées / politique         : ``SESSION_TTL_SECONDS``, ``AUTHORIZATION_TTL_SECONDS``,
                               ``SUMMARY_GRANT_TTL_SECONDS``, ``NONCE_TTL_SECONDS``,
                               ``TIMESTAMP_SKEW_SECONDS``, ``MAX_FAILED_ATTEMPTS``,
                               ``LOCKOUT_BASE_SECONDS`` (valeurs par défaut sûres).
- ``SECURITY_DB_PATH``       : chemin du fichier SQLite local (déf. ``biomedid_security.db``).

La clé de chiffrement des secrets TOTP au repos est **dérivée** de la clé
maîtresse active par HKDF-SHA256 (séparation de domaine), donc aucune variable
supplémentaire n'est nécessaire.
"""
from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend.app.security.errors import ServiceUnavailableError

KEY_SIZE = 32  # AES-256
MIN_SECRET_SIZE = 32
_ACTIVE_PREFIX = "APP_MASTER_KEY"


class ConfigurationError(ServiceUnavailableError):
    """Secret manquant ou invalide : le service ne peut pas démarrer sûrement."""

    code = "SERVICE_UNAVAILABLE"
    http_status = 503


def _require(env: dict, name: str) -> str:
    value = env.get(name)
    if not value:
        raise ConfigurationError(f"Variable d'environnement obligatoire manquante : {name}")
    return value


def _decode_key(value: str, *, name: str, exact: int | None = None, minimum: int | None = None) -> bytes:
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception as exc:
        raise ConfigurationError(f"{name} n'est pas un base64 valide") from exc
    if exact is not None and len(raw) != exact:
        raise ConfigurationError(f"{name} doit décoder exactement {exact} octets")
    if minimum is not None and len(raw) < minimum:
        raise ConfigurationError(f"{name} doit décoder au moins {minimum} octets")
    return raw


def _int_env(env: dict, name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} doit être un entier") from exc


@dataclass(frozen=True)
class SecuritySettings:
    """Paramètres et secrets résolus de la couche sécurité."""

    keyring: dict[str, bytes]
    active_key_version: str
    audit_hmac_key: bytes
    session_secret: bytes
    db_path: str = "biomedid_security.db"
    session_ttl_seconds: int = 1800
    authorization_ttl_seconds: int = 600   # autorisation médicale : expire à 10 min (usecase §3.a)
    summary_grant_ttl_seconds: int = 600
    nonce_ttl_seconds: int = 120
    timestamp_skew_seconds: int = 60
    max_failed_attempts: int = 5
    lockout_base_seconds: int = 30
    insecure_dev: bool = field(default=False)

    def __post_init__(self) -> None:
        if not self.keyring:
            raise ConfigurationError("Trousseau de clés vide")
        if self.active_key_version not in self.keyring:
            raise ConfigurationError("La version de clé active est absente du trousseau")
        for version, key in self.keyring.items():
            if not isinstance(key, (bytes, bytearray)) or len(key) != KEY_SIZE:
                raise ConfigurationError(f"La clé '{version}' doit faire {KEY_SIZE} octets (AES-256)")
        if len(self.audit_hmac_key) < MIN_SECRET_SIZE:
            raise ConfigurationError("AUDIT_HMAC_KEY trop court")
        if len(self.session_secret) < MIN_SECRET_SIZE:
            raise ConfigurationError("SESSION_SECRET trop court")

    @property
    def active_key(self) -> bytes:
        return self.keyring[self.active_key_version]

    @property
    def mfa_wrap_key(self) -> bytes:
        """Clé de chiffrement des secrets TOTP, dérivée de la clé maîtresse active."""
        return HKDF(
            algorithm=hashes.SHA256(),
            length=KEY_SIZE,
            salt=None,
            info=b"biomed-id/mfa-secret-wrap/v1",
        ).derive(self.active_key)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> SecuritySettings:
        env = dict(os.environ) if env is None else env

        active_version = env.get("APP_MASTER_KEY_ACTIVE", "v1")
        keyring: dict[str, bytes] = {}
        # Clé principale -> version "v1".
        keyring["v1"] = _decode_key(_require(env, "APP_MASTER_KEY"), name="APP_MASTER_KEY", exact=KEY_SIZE)
        # Versions de rotation éventuelles : APP_MASTER_KEY_V2, _V3, ...
        for name, value in env.items():
            if name.startswith(_ACTIVE_PREFIX + "_V") and value:
                version = "v" + name[len(_ACTIVE_PREFIX) + 2 :]
                keyring[version] = _decode_key(value, name=name, exact=KEY_SIZE)

        audit_hmac_key = _decode_key(_require(env, "AUDIT_HMAC_KEY"), name="AUDIT_HMAC_KEY", minimum=MIN_SECRET_SIZE)
        session_secret = _decode_key(_require(env, "SESSION_SECRET"), name="SESSION_SECRET", minimum=MIN_SECRET_SIZE)

        return cls(
            keyring=keyring,
            active_key_version=active_version,
            audit_hmac_key=audit_hmac_key,
            session_secret=session_secret,
            db_path=env.get("SECURITY_DB_PATH", "biomedid_security.db"),
            session_ttl_seconds=_int_env(env, "SESSION_TTL_SECONDS", 1800),
            authorization_ttl_seconds=_int_env(env, "AUTHORIZATION_TTL_SECONDS", 600),
            summary_grant_ttl_seconds=_int_env(env, "SUMMARY_GRANT_TTL_SECONDS", 600),
            nonce_ttl_seconds=_int_env(env, "NONCE_TTL_SECONDS", 120),
            timestamp_skew_seconds=_int_env(env, "TIMESTAMP_SKEW_SECONDS", 60),
            max_failed_attempts=_int_env(env, "MAX_FAILED_ATTEMPTS", 5),
            lockout_base_seconds=_int_env(env, "LOCKOUT_BASE_SECONDS", 30),
        )

    @classmethod
    def for_testing(cls) -> SecuritySettings:
        """Paramètres éphémères pour les tests : clés aléatoires, aucune variable d'env."""
        return cls(
            keyring={"v1": os.urandom(KEY_SIZE)},
            active_key_version="v1",
            audit_hmac_key=os.urandom(MIN_SECRET_SIZE),
            session_secret=os.urandom(MIN_SECRET_SIZE),
            db_path=":memory:",
            insecure_dev=True,
        )
