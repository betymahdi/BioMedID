"""Moteur et session SQLAlchemy de la base applicative (E4).

Base **distincte** de la base de sécurité. Chemin configurable par
``APP_DB_PATH`` (défaut ``biomedid_app.db``, ignoré par Git). ``create_all``
crée les tables depuis les modèles.
"""
from __future__ import annotations

import os

from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.models import Base


def make_engine(db_path: str | None = None) -> Engine:
    path = db_path or os.environ.get("APP_DB_PATH", "biomedid_app.db")
    if path == ":memory:":
        # Une seule connexion partagée : sinon chaque session verrait une base vide.
        return create_engine(
            "sqlite://", future=True,
            connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
    return create_engine(f"sqlite:///{path}", future=True, connect_args={"check_same_thread": False})


def init_app_db(engine: Engine) -> None:
    Base.metadata.create_all(engine)
    # SQLite : conserver les dossiers existants sans inférer de nouveaux accords.
    columns = {
        "patients": {"enrolled_by": "TEXT"},
        "medical_summaries": {"blood_group": "TEXT"},
        "emergency_cases": {"informed_at": "REAL", "opposed_at": "REAL",
                            "degraded_reason": "TEXT", "arrived_at": "REAL",
                            "opening_reason": "TEXT"},
    }
    with engine.begin() as conn:
        for table, additions in columns.items():
            existing = {c["name"] for c in inspect(conn).get_columns(table)}
            for name, kind in additions.items():
                if name not in existing:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def open_app_db(db_path: str | None = None) -> sessionmaker[Session]:
    """Crée le moteur + le schéma et renvoie une fabrique de sessions."""
    engine = make_engine(db_path)
    init_app_db(engine)
    return make_session_factory(engine)
