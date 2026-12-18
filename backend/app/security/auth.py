"""Authentification du personnel : mot de passe + TOTP + sessions — SEC-01, SEC-09, SEC-10.

Indépendant de la biométrie patient (séparation SEC-03) :

- **Mot de passe** haché en **argon2id** (paramètres par défaut d'``argon2-cffi`` :
  time_cost=3, memory_cost=65536 Kio, parallelism=4), vérification à temps constant.
- **TOTP** (RFC 6238) via ``pyotp`` : 30 s, 6 chiffres, tolérance ±1 pas, avec
  **anti-rejeu** (on mémorise le dernier pas temporel accepté par compte et on
  refuse tout code déjà consommé). Le secret TOTP est **chiffré au repos** (AES-GCM).
- **Verrouillage** après N échecs, par **compte** et par **adresse IP**, avec
  délai croissant.
- **Login en deux étapes** : le mot de passe ne délivre qu'un jeton partiel
  (``mfa=False``) ; aucun jeton complet n'est émis avant un TOTP valide.
- **Sessions** : jetons compacts signés HMAC-SHA256, à expiration courte,
  **révocables** ; le statut du compte (active/suspended) est revérifié à CHAQUE
  requête, pas seulement au login.

Messages d'erreur **génériques** : on ne distingue pas « compte inconnu » de
« mot de passe invalide ».
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, VerifyMismatchError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.app.security.audit import AuditAction, AuditLogger
from backend.app.security.config import SecuritySettings
from backend.app.security.crypto import NONCE_SIZE
from backend.app.security.errors import (
    AccountLockedError,
    AuthenticationError,
    InputValidationError,
)
from backend.app.security.models import AccountStatus, Actor
from backend.app.security.rbac import Role

_hasher = PasswordHasher()
# Hachage factice pour une vérification à durée comparable quand le compte
# n'existe pas (anti-énumération par chronométrage).
_DUMMY_HASH = _hasher.hash("dummy-password-not-used")
_TOTP_STEP = 30


# ---------------------------------------------------------------------------
# Mots de passe
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise InputValidationError("Mot de passe trop court (>= 8 caractères)")
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, Argon2Error, Exception):  # noqa: BLE001
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except Argon2Error:
        return True


# ---------------------------------------------------------------------------
# Secret TOTP
# ---------------------------------------------------------------------------
def generate_totp_secret() -> str:
    """Graine TOTP base32 compatible avec les applications d'authentification."""
    return pyotp.random_base32()


def encrypt_mfa_secret(settings: SecuritySettings, secret: str, *, staff_id: str) -> bytes:
    nonce = secrets.token_bytes(NONCE_SIZE)
    aad = f"mfa:{staff_id}".encode()
    ct = AESGCM(settings.mfa_wrap_key).encrypt(nonce, secret.encode(), aad)
    return nonce + ct


def decrypt_mfa_secret(settings: SecuritySettings, blob: bytes, *, staff_id: str) -> str:
    aad = f"mfa:{staff_id}".encode()
    try:
        secret = AESGCM(settings.mfa_wrap_key).decrypt(blob[:NONCE_SIZE], blob[NONCE_SIZE:], aad)
    except (InvalidTag, ValueError) as exc:
        raise AuthenticationError("Secret TOTP illisible") from exc
    return secret.decode()


def match_totp_timestep(secret: str, code: str, *, now: float, window: int = 1) -> int | None:
    """Renvoie le pas temporel validé dans la fenêtre ±window, sinon None.

    Le pas est renvoyé pour permettre l'anti-rejeu (refus de réutilisation).
    """
    if not isinstance(code, str) or not code.isascii() or not code.isdigit() or len(code) != 6:
        return None
    totp = pyotp.TOTP(secret)
    base = int(now) // _TOTP_STEP
    for drift in range(-window, window + 1):
        if base + drift < 0:
            continue
        candidate = totp.at(int(now), counter_offset=drift)
        if hmac.compare_digest(candidate, code):
            return base + drift
    return None


def provisioning_uri(secret: str, *, account_name: str, issuer: str = "BioMed-ID") -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=account_name, issuer_name=issuer)


# ---------------------------------------------------------------------------
# Jetons de session signés (HMAC-SHA256)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SessionClaims:
    staff_id: str
    role: str
    session_id: str
    mfa_satisfied: bool
    issued_at: int
    expires_at: int


def _b64url_e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_d(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def issue_session_token(
    settings: SecuritySettings,
    *,
    staff_id: str,
    role: str,
    session_id: str,
    mfa_satisfied: bool,
    issued_at: int,
    ttl_seconds: int,
) -> str:
    payload = {
        "staff_id": staff_id, "role": role, "sid": session_id,
        "mfa": bool(mfa_satisfied), "iat": int(issued_at), "exp": int(issued_at) + int(ttl_seconds),
    }
    body = _b64url_e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(settings.session_secret, body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_e(sig)}"


def verify_session_token(settings: SecuritySettings, token: str, *, now: int) -> SessionClaims:
    if not isinstance(token, str) or token.count(".") != 1:
        raise AuthenticationError("Jeton de session invalide")
    body, sig = token.split(".")
    expected = hmac.new(settings.session_secret, body.encode("ascii"), hashlib.sha256).digest()
    try:
        provided = _b64url_d(sig)
    except Exception as exc:
        raise AuthenticationError("Jeton de session invalide") from exc
    if not hmac.compare_digest(expected, provided):
        raise AuthenticationError("Jeton de session invalide")
    try:
        payload = json.loads(_b64url_d(body))
    except Exception as exc:
        raise AuthenticationError("Jeton de session invalide") from exc
    if int(now) >= int(payload.get("exp", 0)):
        raise AuthenticationError("Session expirée")
    return SessionClaims(
        staff_id=payload["staff_id"], role=payload["role"], session_id=payload["sid"],
        mfa_satisfied=bool(payload["mfa"]), issued_at=int(payload["iat"]), expires_at=int(payload["exp"]),
    )


# ---------------------------------------------------------------------------
# Dépôt SQLite des comptes et compteurs
# ---------------------------------------------------------------------------
class StaffRepository:
    """Accès paramétré à la table ``staff`` et aux compteurs anti-abus."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def create(
        self, *, staff_id: str, role: str, password_hash: str,
        mfa_secret_encrypted: bytes, hospital_id: str = "HOP_DEMO",
    ) -> None:
        self._conn.execute(
            "INSERT INTO staff (staff_id, role, hospital_id, password_hash, mfa_secret_encrypted) "
            "VALUES (?, ?, ?, ?, ?)",
            (staff_id, role, hospital_id, password_hash, mfa_secret_encrypted),
        )
        self._conn.commit()

    def get(self, staff_id: str) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM staff WHERE staff_id = ?", (staff_id,)).fetchone()

    def set_status(self, staff_id: str, status: str) -> int:
        cur = self._conn.execute(
            "UPDATE staff SET status = ?, failed_attempts = 0, locked_until = NULL WHERE staff_id = ?",
            (status, staff_id),
        )
        self._conn.commit()
        return cur.rowcount

    def record_failure(self, staff_id: str, *, attempts: int, locked_until: float | None) -> None:
        self._conn.execute(
            "UPDATE staff SET failed_attempts = ?, locked_until = ? WHERE staff_id = ?",
            (attempts, locked_until, staff_id),
        )
        self._conn.commit()

    def reset_failures(self, staff_id: str) -> None:
        self._conn.execute(
            "UPDATE staff SET failed_attempts = 0, locked_until = NULL WHERE staff_id = ?", (staff_id,)
        )
        self._conn.commit()

    def claim_mfa_timestep(self, staff_id: str, timestep: int) -> bool:
        cur = self._conn.execute(
            "UPDATE staff SET mfa_last_timestep = ? WHERE staff_id = ? AND status = 'active' "
            "AND (mfa_last_timestep IS NULL OR mfa_last_timestep < ?)", (timestep, staff_id, timestep)
        )
        self._conn.commit()
        return cur.rowcount == 1

    # --- throttle par IP ---
    def ip_get(self, ip: str) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM ip_throttle WHERE ip = ?", (ip,)).fetchone()

    def ip_record_failure(self, ip: str, *, attempts: int, locked_until: float | None) -> None:
        self._conn.execute(
            "INSERT INTO ip_throttle (ip, failed_attempts, locked_until) VALUES (?, ?, ?) "
            "ON CONFLICT(ip) DO UPDATE SET failed_attempts = excluded.failed_attempts, "
            "locked_until = excluded.locked_until",
            (ip, attempts, locked_until),
        )
        self._conn.commit()

    def ip_reset(self, ip: str) -> None:
        self._conn.execute("DELETE FROM ip_throttle WHERE ip = ?", (ip,))
        self._conn.commit()

    # --- sessions révoquées ---
    def revoke_session(self, session_id: str, *, now: float, expires_at: float | None) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO revoked_sessions (session_id, revoked_at, expires_at) VALUES (?, ?, ?)",
            (session_id, now, expires_at),
        )
        self._conn.commit()

    def is_session_revoked(self, session_id: str) -> bool:
        return self._conn.execute(
            "SELECT 1 FROM revoked_sessions WHERE session_id = ?", (session_id,)
        ).fetchone() is not None


def create_staff_account(
    conn: sqlite3.Connection,
    settings: SecuritySettings,
    *,
    staff_id: str,
    role: Role | str,
    password: str,
    totp_secret: str | None = None,
    hospital_id: str = "HOP_DEMO",
) -> str:
    """Crée un compte et renvoie le secret TOTP en clair (à provisionner une fois)."""
    role_value = role.value if isinstance(role, Role) else str(role)
    secret = totp_secret or generate_totp_secret()
    StaffRepository(conn).create(
        staff_id=staff_id, role=role_value, password_hash=hash_password(password),
        mfa_secret_encrypted=encrypt_mfa_secret(settings, secret, staff_id=staff_id),
        hospital_id=hospital_id,
    )
    return secret


# ---------------------------------------------------------------------------
# Service d'authentification (orchestration)
# ---------------------------------------------------------------------------
class AuthService:
    """Login en deux étapes, verrouillage, anti-rejeu TOTP et sessions."""

    def __init__(self, conn: sqlite3.Connection, settings: SecuritySettings, audit: AuditLogger):
        self._repo = StaffRepository(conn)
        self._settings = settings
        self._audit = audit

    def _lockout_delay(self, attempts: int) -> float:
        over = attempts - self._settings.max_failed_attempts
        return min(self._settings.lockout_base_seconds * (2**over), 3600)

    def _check_locks(self, row: sqlite3.Row | None, ip: str | None, now: float) -> None:
        if ip:
            ipr = self._repo.ip_get(ip)
            if ipr and ipr["locked_until"] and ipr["locked_until"] > now:
                raise AccountLockedError("Trop de tentatives, réessayez plus tard")
        if row and row["locked_until"] and row["locked_until"] > now:
            raise AccountLockedError("Trop de tentatives, réessayez plus tard")

    def _register_failure(self, row: sqlite3.Row | None, staff_id: str, ip: str | None, now: float) -> None:
        if ip:
            ipr = self._repo.ip_get(ip)
            attempts = (ipr["failed_attempts"] if ipr else 0) + 1
            locked = now + self._lockout_delay(attempts) if attempts >= self._settings.max_failed_attempts else None
            self._repo.ip_record_failure(ip, attempts=attempts, locked_until=locked)
        if row:
            attempts = row["failed_attempts"] + 1
            locked = now + self._lockout_delay(attempts) if attempts >= self._settings.max_failed_attempts else None
            self._repo.record_failure(staff_id, attempts=attempts, locked_until=locked)
            if locked:
                self._audit.record(AuditAction.ACCOUNT_LOCKED, actor=staff_id,
                                   role=row["role"], outcome="locked", reason_code="TOO_MANY_ATTEMPTS")

    def start_login(self, staff_id: str, password: str, *, ip: str | None = None, now: float | None = None) -> str:
        """Étape 1 : mot de passe -> jeton partiel (mfa=False). Erreurs génériques."""
        now = time.time() if now is None else now
        row = self._repo.get(staff_id)
        self._check_locks(row, ip, now)
        # Vérification systématique (même compte inexistant) pour un temps comparable.
        password_ok = verify_password(password, row["password_hash"] if row else _DUMMY_HASH)
        active = bool(row) and row["status"] == AccountStatus.ACTIVE.value
        if not (row and password_ok and active):
            self._register_failure(row, staff_id, ip, now)
            self._audit.record(AuditAction.LOGIN_FAILURE, actor=staff_id,
                               role=row["role"] if row else "unknown", outcome="failure",
                               reason_code="BAD_CREDENTIALS")
            raise AuthenticationError("Identifiants invalides")
        # Succès mot de passe : jeton partiel court, insuffisant pour les routes protégées.
        token = issue_session_token(
            self._settings, staff_id=staff_id, role=row["role"],
            session_id=secrets.token_urlsafe(12), mfa_satisfied=False,
            issued_at=int(now), ttl_seconds=min(120, self._settings.session_ttl_seconds),
        )
        self._audit.record(AuditAction.LOGIN_SUCCESS, actor=staff_id, role=row["role"],
                           outcome="password_ok", reason_code="MFA_PENDING")
        return token

    def complete_login(self, partial_token: str, code: str, *, ip: str | None = None, now: float | None = None) -> str:
        """Étape 2 : TOTP -> jeton complet (mfa=True). Anti-rejeu du code."""
        now = time.time() if now is None else now
        claims = verify_session_token(self._settings, partial_token, now=int(now))
        if claims.mfa_satisfied or self._repo.is_session_revoked(claims.session_id):
            raise AuthenticationError("Session partielle requise")
        self.verify_fresh_code(claims.staff_id, code, ip=ip, now=now)
        return issue_session_token(
            self._settings, staff_id=claims.staff_id, role=claims.role,
            session_id=claims.session_id, mfa_satisfied=True,
            issued_at=int(now), ttl_seconds=self._settings.session_ttl_seconds,
        )

    def verify_fresh_code(self, staff_id: str, code: str, *, ip: str | None = None,
                          now: float | None = None) -> None:
        """Même verrouillage et même compteur pour la connexion et la décision du médecin."""
        now = time.time() if now is None else now
        row = self._repo.get(staff_id)
        if not row or row["status"] != AccountStatus.ACTIVE.value:
            raise AuthenticationError("Session invalide")
        self._check_locks(row, ip, now)
        secret = decrypt_mfa_secret(self._settings, row["mfa_secret_encrypted"], staff_id=staff_id)
        timestep = match_totp_timestep(secret, code, now=now, window=1)
        if timestep is None or not self._repo.claim_mfa_timestep(staff_id, timestep):
            self._register_failure(row, staff_id, ip, now)
            reason = "TOTP_REPLAYED" if timestep is not None else "TOTP_INVALID"
            self._audit.record(AuditAction.MFA_FAILURE, actor=staff_id,
                               role=row["role"], outcome="failure", reason_code=reason)
            raise AuthenticationError("Code à usage unique invalide")
        self._repo.reset_failures(staff_id)
        if ip:
            self._repo.ip_reset(ip)
        self._audit.record(AuditAction.MFA_SUCCESS, actor=staff_id, role=row["role"], outcome="success")

    def authenticate(self, token: str, *, now: float | None = None) -> Actor:
        """Vérifie une session à CHAQUE requête : signature, expiration, révocation,
        statut du compte (un compte suspendu rend la session inutilisable)."""
        now = time.time() if now is None else now
        claims = verify_session_token(self._settings, token, now=int(now))
        if self._repo.is_session_revoked(claims.session_id):
            raise AuthenticationError("Session révoquée")
        row = self._repo.get(claims.staff_id)
        if not row or row["status"] != AccountStatus.ACTIVE.value:
            raise AuthenticationError("Session invalide")
        return Actor(
            staff_id=claims.staff_id, role=Role(row["role"]),
            mfa_satisfied=claims.mfa_satisfied, hospital_id=row["hospital_id"],
            session_id=claims.session_id,
        )

    def revoke(self, token: str, *, now: float | None = None) -> None:
        now = time.time() if now is None else now
        try:
            claims = verify_session_token(self._settings, token, now=int(now))
        except AuthenticationError:
            return
        self._repo.revoke_session(claims.session_id, now=now, expires_at=claims.expires_at)
        self._audit.record(AuditAction.SESSION_REVOKED, actor=claims.staff_id, role=claims.role, outcome="revoked")

    def set_account_status(self, admin: Actor, staff_id: str, status: str, *, now: float | None = None) -> None:
        """Admin uniquement : suspend/réactive un compte (audité). RBAC vérifié par l'appelant."""
        valid = {AccountStatus.ACTIVE.value, AccountStatus.SUSPENDED.value}
        if status not in valid:
            raise InputValidationError("Statut de compte invalide")
        changed = self._repo.set_status(staff_id, status)
        if not changed:
            raise InputValidationError("Compte inexistant")
        action = AuditAction.ACCOUNT_SUSPENDED if status == "suspended" else AuditAction.ACCOUNT_REACTIVATED
        self._audit.record(action, actor=admin.staff_id, role=admin.role, outcome="success", object_ref=staff_id)
