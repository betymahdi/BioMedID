"""S3 — Initialisation de la base SQLite de sécurité."""
from __future__ import annotations

from backend.app.security.db import init_security_db, open_security_db, table_names

EXPECTED_TABLES = {
    "staff",
    "search_authorizations",
    "summary_access_grants",
    "request_nonces",
    "audit_events",
    "revoked_sessions",
    "ip_throttle",
}


def test_init_cree_toutes_les_tables():
    conn = open_security_db(":memory:")
    assert EXPECTED_TABLES <= table_names(conn)


def test_init_est_idempotent():
    conn = open_security_db(":memory:")
    init_security_db(conn)  # second appel sans erreur
    assert EXPECTED_TABLES <= table_names(conn)


def test_insertion_parametree_round_trip():
    conn = open_security_db(":memory:")
    conn.execute(
        "INSERT INTO staff (staff_id, role, password_hash, mfa_secret_encrypted) "
        "VALUES (?, ?, ?, ?)",
        ("STF_1", "doctor", "hash", b"blob"),
    )
    conn.commit()
    row = conn.execute("SELECT role, status FROM staff WHERE staff_id = ?", ("STF_1",)).fetchone()
    assert row["role"] == "doctor"
    assert row["status"] == "active"  # valeur par défaut du schéma


def test_pragma_foreign_keys_actif():
    conn = open_security_db(":memory:")
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
