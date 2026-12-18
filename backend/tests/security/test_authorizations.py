"""S6 — Autorisation médicale et accès résumé (SEC-13, SEC-14).

Tests T15, T26, T27, T28, T29.
"""
from __future__ import annotations

import threading
import time

import pytest

from backend.app.security.audit import AuditLogger
from backend.app.security.authorizations import AuthorizationService, SummaryAccessError
from backend.app.security.config import SecuritySettings
from backend.app.security.db import connect, open_security_db
from backend.app.security.errors import (
    AuthorizationAlreadyUsedError,
    AuthorizationError,
    AuthorizationExpiredError,
    InputValidationError,
    MfaRequiredError,
    SearchNotAuthorizedError,
    SecurityError,
)
from backend.app.security.models import Actor
from backend.app.security.rbac import Role

DOCTOR = Actor(staff_id="STF_doc", role=Role.DOCTOR, mfa_satisfied=True)
AGENT = Actor(staff_id="STF_ag", role=Role.EMERGENCY_AGENT, mfa_satisfied=True)


def _seed_doctor(conn, staff_id="STF_doc", status="active"):
    conn.execute(
        "INSERT INTO staff (staff_id, role, password_hash, mfa_secret_encrypted, status) "
        "VALUES (?, 'doctor', 'h', ?, ?)",
        (staff_id, b"x", status),
    )
    conn.commit()


@pytest.fixture()
def svc():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    _seed_doctor(conn)
    return AuthorizationService(conn, settings, AuditLogger(conn, settings)), conn


# --- Décision 1 : création + consommation ---
def test_medecin_autorise_et_agent_consomme(svc):
    service, _ = svc
    auth_id = service.create_search_authorization(DOCTOR, "CASE_1", "urgence vitale", agent_id="STF_ag", hospital_id="HOP_DEMO")
    row = service.require_search_authorization("CASE_1", auth_id, AGENT)
    assert row["case_id"] == "CASE_1"


def test_mfa_obligatoire_pour_autoriser(svc):
    service, _ = svc
    doc_sans_mfa = Actor(staff_id="STF_doc", role=Role.DOCTOR, mfa_satisfied=False)
    with pytest.raises(MfaRequiredError):
        service.create_search_authorization(doc_sans_mfa, "CASE_1", "raison", agent_id="STF_ag", hospital_id="HOP_DEMO")


def test_justification_vide_refusee(svc):
    service, _ = svc
    with pytest.raises(InputValidationError):
        service.create_search_authorization(DOCTOR, "CASE_1", "   ", agent_id="STF_ag", hospital_id="HOP_DEMO")


# --- T26 : séparation des rôles ---
def test_agent_ne_peut_pas_autoriser(svc):
    service, _ = svc
    with pytest.raises(AuthorizationError):
        service.create_search_authorization(AGENT, "CASE_1", "raison", agent_id="STF_ag", hospital_id="HOP_DEMO")


def test_agent_ne_peut_pas_demander_resume(svc):
    service, _ = svc
    with pytest.raises(AuthorizationError):
        service.request_summary_access(AGENT, "CASE_1", "PAT_1", reason="r")


# --- T27 : refus sans autorisation valide (avant toute extraction) ---
def test_recherche_sans_autorisation_refusee(svc):
    service, _ = svc
    with pytest.raises(SearchNotAuthorizedError):
        service.require_search_authorization("CASE_1", "AUTH_inexistant", AGENT)


# --- T15 / T28 : IDOR, réutilisation, expiration ---
def test_idor_autre_case_id_refuse(svc):
    service, _ = svc
    auth_id = service.create_search_authorization(DOCTOR, "CASE_A", "urgence", agent_id="STF_ag", hospital_id="HOP_DEMO")
    with pytest.raises(SearchNotAuthorizedError):
        service.require_search_authorization("CASE_B", auth_id, AGENT)


def test_reutilisation_refusee(svc):
    service, _ = svc
    auth_id = service.create_search_authorization(DOCTOR, "CASE_1", "urgence", agent_id="STF_ag", hospital_id="HOP_DEMO")
    service.require_search_authorization("CASE_1", auth_id, AGENT)
    with pytest.raises(AuthorizationAlreadyUsedError):
        service.require_search_authorization("CASE_1", auth_id, AGENT)


def test_autorisation_expiree_refusee(svc):
    service, _ = svc
    past = time.time() - 10
    auth_id = service.create_search_authorization(DOCTOR, "CASE_1", "urgence", agent_id="STF_ag", hospital_id="HOP_DEMO", ttl=1, now=past)
    with pytest.raises(AuthorizationExpiredError):
        service.require_search_authorization("CASE_1", auth_id, AGENT)


def test_medecin_suspendu_bloque_la_recherche(svc):
    service, conn = svc
    auth_id = service.create_search_authorization(DOCTOR, "CASE_1", "urgence", agent_id="STF_ag", hospital_id="HOP_DEMO")
    conn.execute("UPDATE staff SET status='suspended' WHERE staff_id='STF_doc'")
    conn.commit()
    with pytest.raises(SearchNotAuthorizedError):
        service.require_search_authorization("CASE_1", auth_id, AGENT)


# --- T28 : concurrence, un seul succès ---
def test_consommation_atomique_concurrence(tmp_path):
    settings = SecuritySettings.for_testing()
    db = str(tmp_path / "concur.db")
    conn = open_security_db(db)
    _seed_doctor(conn)
    service = AuthorizationService(conn, settings, AuditLogger(conn, settings))
    auth_id = service.create_search_authorization(DOCTOR, "CASE_1", "urgence", agent_id="STF_ag", hospital_id="HOP_DEMO")

    results = []
    barrier = threading.Barrier(2)

    def worker():
        c = connect(db)
        s = AuthorizationService(c, settings, AuditLogger(c, settings))
        barrier.wait()
        try:
            s.require_search_authorization("CASE_1", auth_id, AGENT)
            results.append("ok")
        except SecurityError:
            results.append("refused")
        finally:
            c.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 1
    assert results.count("refused") == 1


# --- T29 : deux décisions distinctes, ambiguïté / provenance refusée ---
def test_resume_sans_resultat_de_recherche_refuse(svc):
    """§3.d : sans résultat de recherche enregistré pour ce dossier, pas de résumé."""
    service, _ = svc
    with pytest.raises(SummaryAccessError):
        service.request_summary_access(DOCTOR, "CASE_1", "PAT_1", reason="r")


def test_resume_candidat_non_concluant_refuse(svc):
    """§3.d : un résultat 'inconclusive' n'ouvre aucun accès résumé."""
    service, _ = svc
    service.record_search_result(
        AGENT, "CASE_1", authorization_id="AUTH_x", candidate_id=None,
        decision="inconclusive", candidate_consent=False,
    )
    with pytest.raises(SummaryAccessError):
        service.request_summary_access(DOCTOR, "CASE_1", "PAT_1", reason="r")


def test_resume_candidat_hors_dossier_refuse(svc):
    """§3.d : le serveur ne fait pas confiance au candidate_id du client."""
    service, _ = svc
    service.record_search_result(
        AGENT, "CASE_1", authorization_id="AUTH_x", candidate_id="PAT_7",
        decision="candidate", candidate_consent=True,
    )
    with pytest.raises(SummaryAccessError):
        service.request_summary_access(DOCTOR, "CASE_1", "PAT_8", reason="r")


def test_resume_candidat_sans_consentement_refuse(svc):
    service, _ = svc
    service.record_search_result(
        AGENT, "CASE_1", authorization_id="AUTH_x", candidate_id="PAT_7",
        decision="candidate", candidate_consent=False,
    )
    with pytest.raises(SummaryAccessError):
        service.request_summary_access(DOCTOR, "CASE_1", "PAT_7", reason="r")


def test_deux_decisions_distinctes_et_lecture_resume(svc):
    service, conn = svc
    # Décision 1
    auth_id = service.create_search_authorization(DOCTOR, "CASE_1", "urgence", agent_id="STF_ag", hospital_id="HOP_DEMO")
    service.require_search_authorization("CASE_1", auth_id, AGENT)
    # Résultat de recherche réellement obtenu, enregistré côté serveur (provenance).
    service.record_search_result(
        AGENT, "CASE_1", authorization_id=auth_id, candidate_id="PAT_7",
        decision="candidate", candidate_consent=True,
    )
    # Décision 2 (distincte) : le candidat provient de CE dossier.
    grant_id = service.request_summary_access(DOCTOR, "CASE_1", "PAT_7", reason="corr. forte")
    assert service.can_read_summary(DOCTOR, "CASE_1", "PAT_7", grant_id) is True
    # Anti-IDOR : mauvais candidat -> refus.
    with pytest.raises(SummaryAccessError):
        service.can_read_summary(DOCTOR, "CASE_1", "PAT_8", grant_id)
    # Deux événements d'audit médicaux distincts.
    actions = [e["action"] for e in conn.execute("SELECT action FROM audit_events").fetchall()]
    assert "authorization_created" in actions
    assert "summary_access_granted" in actions
