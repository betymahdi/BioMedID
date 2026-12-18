"""Anti-rejeu des requêtes sensibles — SEC-06, EF-10.

Chaque opération sensible (recherche 1:N, autorisation, accès résumé) porte un
nonce (en-tête ``X-Request-Id``) et un horodatage (``X-Timestamp``). On refuse :

- un horodatage hors fenêtre (± ``timestamp_skew_seconds``) ;
- un nonce déjà vu dans sa fenêtre de validité.

Les nonces sont stockés **hachés en SHA-256** (jamais en clair, table
``request_nonces``), avec expiration et purge automatique. L'insertion s'appuie
sur l'unicité de la clé primaire pour une détection atomique du doublon.
"""
from __future__ import annotations

import hashlib
import math
import sqlite3
import time

from backend.app.security.config import SecuritySettings
from backend.app.security.errors import InputValidationError, ReplayError


def hash_nonce(nonce: str) -> str:
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


class ReplayGuard:
    """Vérifie l'horodatage et consomme le nonce une seule fois (SQLite)."""

    def __init__(self, conn: sqlite3.Connection, settings: SecuritySettings):
        self._conn = conn
        self._skew = settings.timestamp_skew_seconds
        self._ttl = settings.nonce_ttl_seconds

    def purge(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        cur = self._conn.execute("DELETE FROM request_nonces WHERE expires_at <= ?", (now,))
        self._conn.commit()
        return cur.rowcount

    def check(self, nonce: str, timestamp: float, *, actor: str | None = None, now: float | None = None) -> None:
        """Valide l'horodatage puis consomme le nonce. Lève :class:`ReplayError` si rejeu."""
        if not isinstance(nonce, str) or not nonce.strip():
            raise InputValidationError("Nonce de requête (X-Request-Id) manquant")
        try:
            ts = float(timestamp)
        except (TypeError, ValueError) as exc:
            raise InputValidationError("Horodatage (X-Timestamp) invalide") from exc
        now = time.time() if now is None else now
        if not math.isfinite(ts):
            raise InputValidationError("Horodatage non fini")
        if abs(now - ts) > self._skew:
            raise ReplayError("Horodatage hors fenêtre de validité", code="REPLAY_DETECTED")
        self.purge(now)
        try:
            self._conn.execute(
                "INSERT INTO request_nonces (nonce_hash, actor, expires_at) VALUES (?, ?, ?)",
                (hash_nonce(nonce), actor, now + self._ttl),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ReplayError("Requête déjà traitée (nonce rejoué)", code="REPLAY_DETECTED") from exc
