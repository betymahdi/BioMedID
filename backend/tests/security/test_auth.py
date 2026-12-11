"""S4 — Authentification : mot de passe, TOTP anti-rejeu, verrouillage, sessions.

Tests T01, T30, T31 (SEC-01, SEC-09, SEC-10).
"""
from __future__ import annotations

import time

import pyotp
import pytest

from backend.app.security.audit import AuditLogger
from backend.app.security.auth import (
    AuthService,
    create_staff_account,
    decrypt_mfa_secret,
    hash_password,
    verify_password,
)
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.errors import AccountLockedError, AuthenticationError
from backend.app.security.models import Actor
from backend.app.security.rbac import Role


@pytest.fixture()
def env():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    audit = AuditLogger(conn, settings)
    auth = AuthService(conn, settings, audit)
    secret = create_staff_account(conn, settings, staff_id="STF_doc", role=Role.DOCTOR, password="correct horse 42")
    return {"settings": settings, "conn": conn, "audit": audit, "auth": auth, "secret": secret}


def _login(env, code_time=None):
    now = time.time() if code_time is None else code_time
    partial = env["auth"].start_login("STF_doc", "correct horse 42", ip="10.0.0.1", now=now)
    code = pyotp.TOTP(env["secret"]).at(int(now))
    full = env["auth"].complete_login(partial, code, ip="10.0.0.1", now=now)
    return full, now


# --- Mots de passe ---
def test_hash_et_verif_mot_de_passe():
    h = hash_password("super secret 99")
    assert h != "super secret 99"
    assert verify_password("super secret 99", h) is True
    assert verify_password("mauvais", h) is False


def test_secret_totp_chiffre_au_repos(env):
    row = env["conn"].execute("SELECT mfa_secret_encrypted FROM staff WHERE staff_id='STF_doc'").fetchone()
    blob = row["mfa_secret_encrypted"]
    assert env["secret"].encode() not in blob  # pas en clair
    assert decrypt_mfa_secret(env["settings"], blob, staff_id="STF_doc") == env["secret"]


# --- T31 : login mot de passe + TOTP ---
def test_login_complet_mot_de_passe_puis_totp(env):
    full, _ = _login(env)
    actor = env["auth"].authenticate(full)
    assert isinstance(actor, Actor)
    assert actor.role == Role.DOCTOR
    assert actor.mfa_satisfied is True


def test_jeton_partiel_sans_mfa(env):
    partial = env["auth"].start_login("STF_doc", "correct horse 42", ip="10.0.0.1")
    actor = env["auth"].authenticate(partial)
    assert actor.mfa_satisfied is False  # insuffisant pour les routes protégées


# --- T01 : TOTP erroné et rejeu ---
def test_totp_errone_refuse(env):
    partial = env["auth"].start_login("STF_doc", "correct horse 42")
    with pytest.raises(AuthenticationError):
        env["auth"].complete_login(partial, "000000")


def test_totp_rejeu_refuse(env):
    """Un même code TOTP ne peut pas servir deux fois (anti-rejeu)."""
    now = time.time()
    _login(env, code_time=now)
    # Re-tentative avec le MÊME code (même pas temporel) -> refus.
    partial2 = env["auth"].start_login("STF_doc", "correct horse 42", now=now)
    code = pyotp.TOTP(env["secret"]).at(int(now))
    with pytest.raises(AuthenticationError):
        env["auth"].complete_login(partial2, code, now=now)
    # Un événement d'échec MFA a été audité.
    events = env["audit"].read_events(Role.AUDITOR)
    assert any(e["action"] == "mfa_failure" for e in events)


# --- T31 : verrouillage après N échecs ---
def test_verrouillage_apres_essais(env):
    for _ in range(env["settings"].max_failed_attempts):
        with pytest.raises(AuthenticationError):
            env["auth"].start_login("STF_doc", "mauvais", ip="10.0.0.9")
    # Même avec le bon mot de passe, le compte/IP est verrouillé.
    with pytest.raises(AccountLockedError):
        env["auth"].start_login("STF_doc", "correct horse 42", ip="10.0.0.9")


def test_compte_inconnu_erreur_generique(env):
    with pytest.raises(AuthenticationError) as exc:
        env["auth"].start_login("INEXISTANT", "peu importe", ip="10.0.0.2")
    # Message générique : ne révèle pas l'existence du compte.
    assert "inconnu" not in str(exc.value).lower()


# --- T30 : compte suspendu ---
def test_compte_suspendu_connexion_refusee(env):
    admin = Actor(staff_id="STF_admin", role=Role.ADMIN, mfa_satisfied=True)
    env["auth"].set_account_status(admin, "STF_doc", "suspended")
    with pytest.raises(AuthenticationError):
        env["auth"].start_login("STF_doc", "correct horse 42")


def test_compte_suspendu_session_existante_inutilisable(env):
    full, _ = _login(env)
    # La session fonctionne tant que le compte est actif.
    assert env["auth"].authenticate(full).mfa_satisfied is True
    admin = Actor(staff_id="STF_admin", role=Role.ADMIN, mfa_satisfied=True)
    env["auth"].set_account_status(admin, "STF_doc", "suspended")
    # Statut revérifié à chaque requête : la session devient inutilisable.
    with pytest.raises(AuthenticationError):
        env["auth"].authenticate(full)


def test_revocation_de_session(env):
    full, _ = _login(env)
    env["auth"].revoke(full)
    with pytest.raises(AuthenticationError):
        env["auth"].authenticate(full)


def test_suspension_et_reactivation_auditees(env):
    admin = Actor(staff_id="STF_admin", role=Role.ADMIN, mfa_satisfied=True)
    env["auth"].set_account_status(admin, "STF_doc", "suspended")
    env["auth"].set_account_status(admin, "STF_doc", "active")
    actions = [e["action"] for e in env["audit"].read_events(Role.AUDITOR)]
    assert "account_suspended" in actions
    assert "account_reactivated" in actions
