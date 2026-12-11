"""Accès SQLite de la couche sécurité — SEC-11, concurrence (SEC-13).

``db.py`` fournit la connexion et l'initialisation du schéma (``schema.sql``).
**Toutes** les requêtes de la couche sécurité sont paramétrées (jamais de
f-string SQL), ici comme dans les dépôts des autres modules.

La consommation atomique à usage unique des autorisations (usage concurrent)
repose sur ``UPDATE ... WHERE status='active' ...`` + ``rowcount`` (voir
:mod:`backend.app.security.authorizations`). ``busy_timeout`` évite les
``database is locked`` entre threads.
"""
from __future__ import annotations

import pathlib
import sqlite3

_SCHEMA_PATH = pathlib.Path(__file__).with_name("schema.sql")


def connect(db_path: str) -> sqlite3.Connection:
    """Ouvre une connexion SQLite configurée (lignes nommées, clés étrangères)."""
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if db_path != ":memory:":
        # WAL : meilleure concurrence lecture/écriture pour une base fichier.
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_security_db(conn: sqlite3.Connection) -> None:
    """Crée les tables de la couche sécurité si elles n'existent pas."""
    schema = _SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(schema)
    conn.commit()


def open_security_db(db_path: str) -> sqlite3.Connection:
    """Connexion + initialisation du schéma en un appel."""
    conn = connect(db_path)
    init_security_db(conn)
    return conn


def table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row["name"] for row in rows}
