"""S11 — Preuves de non-fuite (SEC-04, SEC-08). Tests T03/T21 et T17."""
from __future__ import annotations

import json

import pyotp

from backend.app.security.audit import AuditLogger
from backend.app.security.auth import AuthService, create_staff_account
from backend.app.security.authorizations import AuthorizationService
from backend.app.security.config import SecuritySettings
from backend.app.security.crypto import TemplateCrypto
from backend.app.security.db import open_security_db
from backend.app.security.errors import SecurityError
from backend.app.security.models import Actor
from backend.app.security.rbac import Role


def test_t03_pas_de_gabarit_en_clair_dans_le_fichier_sqlite(tmp_path):
    """Un gabarit chiffré stocké en base ne laisse pas ses octets d'origine."""
    settings = SecuritySettings.for_testing()
    db = tmp_path / "refs.db"
    conn = open_security_db(str(db))
    # Table analogue à celle d'E4 (biometric_references).
    conn.execute(
        "CREATE TABLE biometric_references "
        "(patient_id TEXT, encrypted_blob TEXT, crypto_nonce TEXT, key_version TEXT)"
    )
    crypto = TemplateCrypto(settings)
    marker = b"\xde\xad\xbe\xef" * 512  # 2048 octets reconnaissables
    rec = crypto.encrypt_template(
        marker, patient_id="PAT_001", modality="face",
        template_format="float32-l2-512-v1", engine_version="2.6.0",
    )
    conn.execute(
        "INSERT INTO biometric_references VALUES (?, ?, ?, ?)",
        ("PAT_001", rec["encrypted_blob"], rec["crypto_nonce"], rec["key_version"]),
    )
    conn.commit()
    conn.close()
    raw = db.read_bytes()
    assert marker not in raw
    assert b"\xde\xad\xbe\xef\xde\xad\xbe\xef" not in raw  # pas même un fragment


def test_t17_aucune_donnee_sensible_dans_l_audit():
    """Après plusieurs opérations, l'audit ne contient ni secret, ni gabarit, ni mdp."""
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    audit = AuditLogger(conn, settings)
    auth = AuthService(conn, settings, audit)
    authz = AuthorizationService(conn, settings, audit)

    password = "Tr3s-Secret-Pw"
    secret = create_staff_account(conn, settings, staff_id="STF_doc", role=Role.DOCTOR, password=password)

    # Login complet (génère des événements d'audit).
    now = __import__("time").time()
    partial = auth.start_login("STF_doc", password, now=now)
    auth.complete_login(partial, pyotp.TOTP(secret).at(int(now)), now=now)

    doctor = Actor(staff_id="STF_doc", role=Role.DOCTOR, mfa_satisfied=True)
    auth_id = authz.create_search_authorization(
        doctor, "CASE_1", "urgence vitale secret-medical", agent_id="STF_ag", hospital_id="HOP_DEMO")
    agent = Actor(staff_id="STF_ag", role=Role.EMERGENCY_AGENT, mfa_satisfied=True)
    authz.require_search_authorization("CASE_1", auth_id, agent)

    # Scanner tout le contenu de l'audit (et des tables de sécurité).
    rows = conn.execute("SELECT * FROM audit_events").fetchall()
    dump = json.dumps([dict(r) for r in rows], default=str)

    assert password not in dump
    assert secret not in dump
    # Le motif de justification médicale ne doit pas être recopié tel quel.
    assert "secret-medical" not in dump
    # Aucune colonne biométrique ne figure dans le schéma d'audit.
    columns = {d[0] for d in conn.execute("SELECT * FROM audit_events").description}
    assert columns & {"template", "embedding", "image", "secret", "password"} == set()


def test_messages_d_erreur_sans_secret():
    """Les erreurs de sécurité ne divulguent ni secret ni donnée sensible."""
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    auth = AuthService(conn, settings, AuditLogger(conn, settings))
    create_staff_account(conn, settings, staff_id="STF_x", role=Role.DOCTOR, password="Bon-Mot-De-Passe")
    try:
        auth.start_login("STF_x", "mauvais", ip="1.2.3.4")
    except SecurityError as exc:
        msg = str(exc).lower()
        assert "mauvais" not in msg  # ne renvoie pas le mot de passe tenté
        assert "bon-mot-de-passe" not in msg
