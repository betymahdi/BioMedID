"""S10 — Script de création des comptes de démo."""
from __future__ import annotations

import pathlib
import sys

from backend.app.security.auth import decrypt_mfa_secret
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.rbac import Role

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
from scripts.seed_demo_staff import DEMO_ACCOUNTS, seed_demo_staff


def test_seed_cree_cinq_comptes_distincts():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    creds = seed_demo_staff(conn, settings)
    assert len(creds) == 5
    assert {c["role"] for c in creds} == {r.value for r in Role}
    n = conn.execute("SELECT COUNT(*) AS n FROM staff").fetchone()["n"]
    assert n == 5


def test_seed_mots_de_passe_aleatoires_et_haches():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    creds = seed_demo_staff(conn, settings)
    passwords = {c["password"] for c in creds}
    assert len(passwords) == 5  # tous différents
    row = conn.execute("SELECT password_hash FROM staff WHERE staff_id = ?", ("STF_doctor",)).fetchone()
    assert row["password_hash"].startswith("$argon2")
    assert all(c["password"] not in row["password_hash"] for c in creds)


def test_seed_secret_totp_chiffre():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    creds = seed_demo_staff(conn, settings)
    doctor = next(c for c in creds if c["staff_id"] == "STF_doctor")
    row = conn.execute("SELECT mfa_secret_encrypted FROM staff WHERE staff_id = ?", ("STF_doctor",)).fetchone()
    blob = row["mfa_secret_encrypted"]
    assert doctor["totp_secret"].encode() not in blob  # pas en clair
    assert decrypt_mfa_secret(settings, blob, staff_id="STF_doctor") == doctor["totp_secret"]


def test_demo_accounts_couvre_tous_les_roles():
    assert set(DEMO_ACCOUNTS) == set(Role)
