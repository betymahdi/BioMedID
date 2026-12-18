"""Migration idempotente des colonnes ajoutées par le portage (§3).

Prouve qu'une base **préexistante** (ancienne version, sans `agent_id`/`hospital_id`/
`purpose`) est mise à niveau par `init_security_db`, au lieu de casser au premier
`create_search_authorization`.
"""
from __future__ import annotations

import sqlite3

from backend.app.security.db import connect, init_security_db


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_colonnes_ajoutees_sur_base_ancienne():
    conn = connect(":memory:")
    # Simule une base d'une version antérieure : table sans les nouvelles colonnes.
    conn.execute(
        "CREATE TABLE search_authorizations ("
        " authorization_id TEXT PRIMARY KEY, case_id TEXT, doctor_id TEXT, status TEXT)"
    )
    conn.commit()
    assert "agent_id" not in _columns(conn, "search_authorizations")

    init_security_db(conn)  # doit migrer sans erreur

    cols = _columns(conn, "search_authorizations")
    assert {"agent_id", "hospital_id", "purpose"} <= cols
    # La nouvelle table de provenance a bien été créée.
    assert _columns(conn, "authorized_search_results")


def test_migration_idempotente():
    conn = connect(":memory:")
    init_security_db(conn)
    before = _columns(conn, "search_authorizations")
    init_security_db(conn)  # second appel : aucun doublon, aucune erreur
    assert _columns(conn, "search_authorizations") == before
