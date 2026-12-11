"""S8 — Journal d'audit expurgé et chaîné (SEC-07, SEC-08, EF-12)."""
from __future__ import annotations

import pytest

from backend.app.security.audit import AuditAction, AuditLogger
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.errors import AuthorizationError
from backend.app.security.rbac import Role


def _logger():
    conn = open_security_db(":memory:")
    return AuditLogger(conn, SecuritySettings.for_testing()), conn


def test_enregistrement_et_chaine_valide():
    logger, _ = _logger()
    logger.record(AuditAction.LOGIN_SUCCESS, actor="STF_doc", role=Role.DOCTOR, outcome="success")
    logger.record(AuditAction.AUTHORIZATION_CREATED, actor="STF_doc", role=Role.DOCTOR,
                  outcome="success", case_id="CASE_1", authorization_id="AUTH_1")
    assert logger.count() == 2
    assert logger.verify_audit_chain() is True


def test_chaine_detecte_une_modification():
    logger, conn = _logger()
    logger.record(AuditAction.LOGIN_SUCCESS, actor="STF_doc", role=Role.DOCTOR, outcome="success")
    logger.record(AuditAction.SEARCH_PERFORMED, actor="STF_ag", role=Role.EMERGENCY_AGENT,
                  outcome="success", case_id="CASE_1")
    # Altération directe d'un événement en base.
    conn.execute("UPDATE audit_events SET outcome = 'tampered' WHERE event_id = 1")
    conn.commit()
    assert logger.verify_audit_chain() is False


def test_chaine_detecte_une_suppression():
    logger, conn = _logger()
    logger.record(AuditAction.LOGIN_SUCCESS, actor="a", role=Role.DOCTOR, outcome="success")
    logger.record(AuditAction.LOGIN_SUCCESS, actor="b", role=Role.DOCTOR, outcome="success")
    logger.record(AuditAction.LOGIN_SUCCESS, actor="c", role=Role.DOCTOR, outcome="success")
    # Suppression d'un événement au milieu : le prev_hmac du suivant ne colle plus.
    conn.execute("DELETE FROM audit_events WHERE event_id = 2")
    conn.commit()
    assert logger.verify_audit_chain() is False


def test_lecture_reservee_a_l_auditeur():
    logger, _ = _logger()
    logger.record(AuditAction.LOGIN_SUCCESS, actor="x", role=Role.DOCTOR, outcome="success")
    for role in (Role.DOCTOR, Role.EMERGENCY_AGENT, Role.ADMIN, Role.ENROLLMENT_AGENT):
        with pytest.raises(AuthorizationError):
            logger.read_events(role)
    events = logger.read_events(Role.AUDITOR)
    assert len(events) == 1


def test_sortie_expurgee_sans_hmac_interne():
    logger, _ = _logger()
    logger.record(AuditAction.SEARCH_REFUSED, actor="ag", role=Role.EMERGENCY_AGENT,
                  outcome="refused", reason_code="SEARCH_NOT_AUTHORIZED", case_id="CASE_9")
    event = logger.read_events(Role.AUDITOR)[0]
    # Aucune colonne de secret/HMAC n'est exposée au lecteur.
    assert "hmac" not in event and "prev_hmac" not in event
    assert set(event) == {
        "event_id", "timestamp", "actor", "role", "action", "object_ref",
        "outcome", "reason_code", "case_id", "authorization_id",
    }


def test_record_sans_champ_libre_pour_donnees_sensibles():
    """L'API record() n'a aucun paramètre libre : impossible d'y injecter un
    gabarit, une clé ou une donnée médicale (expurgation par construction)."""
    import inspect

    params = set(inspect.signature(AuditLogger.record).parameters)
    forbidden = {"extra", "data", "payload", "template", "image", "embedding", "secret"}
    assert params & forbidden == set()
