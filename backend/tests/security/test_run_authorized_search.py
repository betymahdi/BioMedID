"""run_authorized_search : rejet EXPLICITE d'une décision de moteur invalide.

La décision 1:N est binaire (`candidate`/`inconclusive`). Un moteur injecté qui
renvoie autre chose est refusé clairement, et la provenance n'est **pas** écrite.
"""
from __future__ import annotations

import os
import time

import pytest

from backend.app.security.access import SecurityServices, run_authorized_search
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.errors import InputValidationError
from backend.app.security.models import Actor
from backend.app.security.rbac import Role

HOSP = "HOP_CASA"
DOCTOR = Actor(staff_id="STF_doc", role=Role.DOCTOR, mfa_satisfied=True, hospital_id=HOSP)
AGENT = Actor(staff_id="STF_ag", role=Role.EMERGENCY_AGENT, mfa_satisfied=True, hospital_id=HOSP)


def _services():
    conn = open_security_db(":memory:")
    conn.execute(
        "INSERT INTO staff (staff_id, role, hospital_id, password_hash, mfa_secret_encrypted, status) "
        "VALUES ('STF_doc','doctor',?,'h',?,'active')", (HOSP, b"x"))
    conn.commit()
    return conn, SecurityServices.build(conn, SecuritySettings.for_testing())


def _enc(services):
    return [{**services.crypto.encrypt_template(os.urandom(2048), patient_id="PAT_1", modality="face",
                                                template_format="float32-l2-512-v1", engine_version="2.6.0"),
             "patient_id": "PAT_1", "modality": "face", "template_format": "float32-l2-512-v1",
             "engine_version": "2.6.0", "status": "active"}]


def test_decision_moteur_hors_vocabulaire_rejetee():
    conn, services = _services()
    now = time.time()
    auth = services.authz.create_search_authorization(
        DOCTOR, "CASE_1", "urgence vitale", agent_id="STF_ag", hospital_id=HOSP, now=now)

    def bad_engine(**_kw):
        return {"decision": "ambiguous", "candidate_id": "PAT_1"}

    with pytest.raises(InputValidationError):
        run_authorized_search(
            services, agent=AGENT, case_id="CASE_1", gallery_id="G",
            authorization_id=auth, nonce="n1", timestamp=now,
            encrypted_records=_enc(services), engine_runner=bad_engine, now=now)

    # Provenance NON écrite : aucun résultat de recherche pour ce dossier.
    row = conn.execute(
        "SELECT * FROM authorized_search_results WHERE case_id='CASE_1'").fetchone()
    assert row is None


def test_decision_moteur_valide_acceptee():
    conn, services = _services()
    now = time.time()
    auth = services.authz.create_search_authorization(
        DOCTOR, "CASE_2", "urgence vitale", agent_id="STF_ag", hospital_id=HOSP, now=now)

    def good_engine(**kw):
        return {"decision": "candidate", "candidate_id": "PAT_1",
                "identity_status": "unconfirmed", "case_id": kw["case_id"],
                "authorization_id": kw["authorization_id"]}

    result = run_authorized_search(
        services, agent=AGENT, case_id="CASE_2", gallery_id="G",
        authorization_id=auth, nonce="n2", timestamp=now,
        encrypted_records=_enc(services), engine_runner=good_engine, now=now)
    assert result["decision"] == "candidate"
    row = conn.execute("SELECT decision FROM authorized_search_results WHERE case_id='CASE_2'").fetchone()
    assert row["decision"] == "candidate"
