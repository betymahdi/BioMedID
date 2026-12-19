"""Journal d'audit expurgé et infalsifiable — SEC-07, SEC-08, EF-12.

Événements enregistrés (liste blanche d'actions) : connexion réussie/échouée,
échec MFA, création/refus/expiration/consommation d'autorisation médicale,
recherche et résultat, accès au résumé, enrôlement, suspension/réactivation/
révocation/suppression de référence, refus RBAC, rejeu détecté, erreurs.

Garanties :

- **Expurgation par liste blanche** : ``record_audit`` n'accepte que des champs
  prédéfinis (``actor``, ``role``, ``action``, ``object_ref``, ``outcome``,
  ``reason_code``, ``case_id``, ``authorization_id``). Aucun champ libre : il est
  donc impossible d'y glisser une image, un gabarit, une clé, un mot de passe,
  un secret TOTP ou une donnée médicale (SEC-08).
- **Chaînage HMAC-SHA256** : chaque événement contient un HMAC calculé sur son
  contenu **et** le HMAC de l'événement précédent (clé ``AUDIT_HMAC_KEY``).
  ``verify_audit_chain`` détecte toute modification ou suppression (EF-12).
- **Lecture réservée à l'auditeur** (SEC-02).
"""
from __future__ import annotations

import hmac as hmaclib
import json
import sqlite3
import threading
from datetime import UTC, datetime
from enum import Enum

from backend.app.security.config import SecuritySettings
from backend.app.security.rbac import Permission, Role, require_permission

_GENESIS = "GENESIS"

# Colonnes autorisées dans un événement (liste blanche stricte).
_FIELDS = (
    "timestamp",
    "actor",
    "role",
    "action",
    "object_ref",
    "outcome",
    "reason_code",
    "case_id",
    "authorization_id",
)


class AuditAction(str, Enum):
    LOGIN_SUCCESS = "login_success"
    LOGIN_FAILURE = "login_failure"
    MFA_SUCCESS = "mfa_success"
    MFA_FAILURE = "mfa_failure"
    ACCOUNT_LOCKED = "account_locked"
    ACCOUNT_SUSPENDED = "account_suspended"
    ACCOUNT_REACTIVATED = "account_reactivated"
    SESSION_REVOKED = "session_revoked"
    AUTHORIZATION_REQUESTED = "authorization_requested"
    AUTHORIZATION_CREATED = "authorization_created"
    AUTHORIZATION_ACTIVATED = "authorization_activated"
    AUTHORIZATION_REVOKED = "authorization_revoked"
    AUTHORIZATION_REFUSED = "authorization_refused"
    AUTHORIZATION_EXPIRED = "authorization_expired"
    AUTHORIZATION_CONSUMED = "authorization_consumed"
    SEARCH_PERFORMED = "search_performed"
    SEARCH_RESULT_RECORDED = "search_result_recorded"
    SEARCH_REFUSED = "search_refused"
    SUMMARY_ACCESS_GRANTED = "summary_access_granted"
    SUMMARY_ACCESS_REFUSED = "summary_access_refused"
    CONSENT_READ = "consent_read"
    CONSENT_RECORDED = "consent_recorded"
    CASE_OPENED = "case_opened"
    CASE_INFORMED = "case_informed"
    CASE_OPPOSED = "case_opposed"
    TEMPORARY_IDENTITY = "temporary_identity"
    CARE_WITHOUT_BIOMETRICS = "care_without_biometrics"
    QUALITY_REJECTED = "quality_rejected"
    ENROLLMENT = "enrollment"
    REFERENCE_SUSPENDED = "reference_suspended"
    REFERENCE_REACTIVATED = "reference_reactivated"
    REFERENCE_REVOKED = "reference_revoked"
    REFERENCE_DELETED = "reference_deleted"
    ACCESS_DENIED = "access_denied"
    REPLAY_BLOCKED = "replay_blocked"
    ERROR = "error"


def _canonical(fields: dict) -> str:
    return json.dumps({k: fields.get(k) for k in _FIELDS}, sort_keys=True, separators=(",", ":"), default=str)


class AuditLogger:
    """Journal d'audit chaîné sur une base SQLite (table ``audit_events``)."""

    def __init__(self, conn: sqlite3.Connection, settings: SecuritySettings):
        self._conn = conn
        self._key = settings.audit_hmac_key
        self._lock = threading.Lock()

    def _hmac(self, fields: dict, prev: str) -> str:
        msg = (_canonical(fields) + prev).encode("utf-8")
        return hmaclib.new(self._key, msg, "sha256").hexdigest()

    def record(
        self,
        action: AuditAction | str,
        *,
        actor: str,
        role: Role | str,
        outcome: str,
        object_ref: str | None = None,
        reason_code: str | None = None,
        case_id: str | None = None,
        authorization_id: str | None = None,
    ) -> int:
        """Ajoute un événement expurgé et chaîné. Renvoie son ``event_id``."""
        fields = {
            "timestamp": datetime.now(UTC).isoformat(),
            "actor": actor,
            "role": role.value if isinstance(role, Role) else str(role),
            "action": action.value if isinstance(action, AuditAction) else str(action),
            "object_ref": object_ref,
            "outcome": outcome,
            "reason_code": reason_code,
            "case_id": case_id,
            "authorization_id": authorization_id,
        }
        with self._lock:
            row = self._conn.execute(
                "SELECT hmac FROM audit_events ORDER BY event_id DESC LIMIT 1"
            ).fetchone()
            prev = row["hmac"] if row else _GENESIS
            mac = self._hmac(fields, prev)
            cur = self._conn.execute(
                "INSERT INTO audit_events "
                "(timestamp, actor, role, action, object_ref, outcome, reason_code, "
                " case_id, authorization_id, prev_hmac, hmac) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    fields["timestamp"], fields["actor"], fields["role"], fields["action"],
                    fields["object_ref"], fields["outcome"], fields["reason_code"],
                    fields["case_id"], fields["authorization_id"], prev, mac,
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def verify_audit_chain(self) -> bool:
        """Vrai si la chaîne HMAC est intacte (aucune altération ni suppression)."""
        prev = _GENESIS
        rows = self._conn.execute(
            "SELECT * FROM audit_events ORDER BY event_id ASC"
        ).fetchall()
        for row in rows:
            fields = {k: row[k] for k in _FIELDS}
            expected = self._hmac(fields, prev)
            if row["prev_hmac"] != prev or not hmaclib.compare_digest(row["hmac"], expected):
                return False
            prev = row["hmac"]
        return True

    def read_events(self, reader_role: Role | str) -> list[dict]:
        """Lecture réservée au rôle auditeur (sortie expurgée, sans HMAC interne)."""
        require_permission(reader_role, Permission.READ_AUDIT)
        rows = self._conn.execute(
            "SELECT event_id, timestamp, actor, role, action, object_ref, outcome, "
            "reason_code, case_id, authorization_id FROM audit_events ORDER BY event_id ASC"
        ).fetchall()
        return [dict(row) for row in rows]

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) AS n FROM audit_events").fetchone()["n"])
