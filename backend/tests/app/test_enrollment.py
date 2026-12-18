"""Enrôlement et cycle de vie des références (§4.4, §3.e, §3.f).

Vecteurs biométriques SYNTHÉTIQUES étiquetés (pas de torch, pas de données
réelles). Prouve : consentement obligatoire, stockage BioHash chiffré (jamais de
vecteur en clair), séparation enrôlement/admin, suspension/réactivation, et que
la **révocation supprime le BioHash**.
"""
from __future__ import annotations

import numpy as np
import pytest
from sqlalchemy import select

from backend.app.biohash.config import BioHashSettings
from backend.app.db.base import open_app_db
from backend.app.db.models import (
    ACTIVE,
    REVOKED,
    SUSPENDED,
    BiometricReference,
    Patient,
)
from backend.app.enrollment.service import ConsentInput, EnrollmentService, SummaryInput
from backend.app.security.audit import AuditLogger
from backend.app.security.config import SecuritySettings
from backend.app.security.crypto import TemplateCrypto
from backend.app.security.db import open_security_db
from backend.app.security.errors import InputValidationError, LifecycleError
from backend.app.security.models import Actor
from backend.app.security.rbac import Role

AGENT = Actor(staff_id="STF_enr", role=Role.ENROLLMENT_AGENT, mfa_satisfied=True, hospital_id="HOP_CASA")
ADMIN = Actor(staff_id="STF_adm", role=Role.ADMIN, mfa_satisfied=True, hospital_id="HOP_CASA")
DOCTOR = Actor(staff_id="STF_doc", role=Role.DOCTOR, mfa_satisfied=True, hospital_id="HOP_CASA")
CONSENT = ConsentInput(granted=True, notice_version="v1", emergency=True, summary=True,
                       informed=True, identity_checked=True)


def _vec(dim, seed):
    v = np.random.default_rng(seed).standard_normal(dim)
    return v / np.linalg.norm(v)


@pytest.fixture()
def svc():
    sec = SecuritySettings.for_testing()
    sec_conn = open_security_db(":memory:")
    audit = AuditLogger(sec_conn, sec)
    biohash = BioHashSettings.from_key(b"K" * 32, hospital_id="HOP_CASA")
    sf = open_app_db(":memory:")
    service = EnrollmentService(sf, biohash, TemplateCrypto(sec), audit)
    return service, sf


def _enroll(service, *, seed=1, both=True):
    captures = {"face": _vec(512, seed)}
    if both:
        captures["fingerprint"] = _vec(640, seed + 100)
    return service.enroll_patient(AGENT, captures=captures, consent=CONSENT,
                                  medical_summary=SummaryInput(vital_alerts="allergie pénicilline"))


# --- Enrôlement et stockage BioHash chiffré ---
def test_enrolement_cree_references_chiffrees(svc):
    service, sf = svc
    res = _enroll(service)
    assert res.patient_id.startswith("PAT_")
    assert set(res.modalities) == {"face", "fingerprint"}
    with sf() as s:
        refs = list(s.scalars(select(BiometricReference).where(BiometricReference.patient_id == res.patient_id)))
        assert len(refs) == 2
        for r in refs:
            assert r.status == ACTIVE
            assert r.encrypted_blob and r.crypto_nonce  # BioHash chiffré présent
            assert r.template_format.startswith("biohash-")


def test_aucun_vecteur_en_clair_en_base(svc):
    service, sf = svc
    vec = _vec(512, 7)
    res = service.enroll_patient(AGENT, captures={"face": vec}, consent=CONSENT)
    with sf() as s:
        ref = s.scalars(select(BiometricReference).where(BiometricReference.patient_id == res.patient_id)).one()
        # Les octets du blob chiffré ne contiennent pas les octets du vecteur brut.
        assert vec.astype("<f4").tobytes() not in (ref.encrypted_blob or "").encode()


def test_consentement_obligatoire(svc):
    service, _ = svc
    with pytest.raises(InputValidationError):
        service.enroll_patient(AGENT, captures={"face": _vec(512, 1)},
                               consent=ConsentInput(granted=False, notice_version="v1"))


def test_role_non_enroleur_refuse(svc):
    service, _ = svc
    from backend.app.security.errors import AuthorizationError
    with pytest.raises(AuthorizationError):
        service.enroll_patient(DOCTOR, captures={"face": _vec(512, 1)}, consent=CONSENT)


# --- Séparation enrôlement / admin (§3.e) ---
def test_agent_enroleur_ne_suspend_pas(svc):
    service, _ = svc
    res = _enroll(service)
    from backend.app.security.errors import AuthorizationError
    with pytest.raises(AuthorizationError):
        service.suspend_reference(AGENT, res.patient_id)


def test_admin_n_enrole_pas(svc):
    service, _ = svc
    from backend.app.security.errors import AuthorizationError
    with pytest.raises(AuthorizationError):
        service.enroll_patient(ADMIN, captures={"face": _vec(512, 1)}, consent=CONSENT)


# --- Cycle de vie : suspension / réactivation / révocation (§3.f) ---
def test_suspension_puis_reactivation(svc):
    service, sf = svc
    res = _enroll(service)
    service.suspend_reference(ADMIN, res.patient_id)
    with sf() as s:
        assert s.get(Patient, res.patient_id).status == SUSPENDED
        assert all(r.status == SUSPENDED for r in s.scalars(
            select(BiometricReference).where(BiometricReference.patient_id == res.patient_id)))
    service.reactivate_reference(ADMIN, res.patient_id)
    with sf() as s:
        assert s.get(Patient, res.patient_id).status == ACTIVE


def test_revocation_supprime_le_biohash(svc):
    service, sf = svc
    res = _enroll(service)
    service.revoke_reference(ADMIN, res.patient_id)
    with sf() as s:
        patient = s.get(Patient, res.patient_id)
        assert patient.status == REVOKED
        for r in s.scalars(select(BiometricReference).where(BiometricReference.patient_id == res.patient_id)):
            assert r.status == REVOKED
            assert r.encrypted_blob is None  # BioHash supprimé (§3.f)
            assert r.crypto_nonce is None
            assert r.key_version is None


def test_reference_revoquee_non_reactivable(svc):
    service, _ = svc
    res = _enroll(service)
    service.revoke_reference(ADMIN, res.patient_id)
    with pytest.raises(LifecycleError):
        service.reactivate_reference(ADMIN, res.patient_id)


def test_revocation_consentement_optout(svc):
    service, sf = svc
    res = _enroll(service)
    service.revoke_consent(AGENT, res.patient_id)  # opt-out à la demande du patient
    with sf() as s:
        assert s.get(Patient, res.patient_id).status == REVOKED
        for r in s.scalars(select(BiometricReference).where(BiometricReference.patient_id == res.patient_id)):
            assert r.encrypted_blob is None  # BioHash supprimé


# --- Lecture des références actives (pour la recherche 1:N) ---
def test_active_references_exclut_suspendu(svc):
    service, _ = svc
    res = _enroll(service, both=False)
    assert len(service.active_references("HOP_CASA", "face")) == 1
    service.suspend_reference(ADMIN, res.patient_id)
    assert service.active_references("HOP_CASA", "face") == []


def test_rotation_exclut_les_anciens_codes_et_leurs_resumes(svc):
    service, sf = svc
    old = _enroll(service)
    new_key = BioHashSettings.from_key(b"B" * 32, hospital_id=AGENT.hospital_id)
    rotated = EnrollmentService(sf, new_key, service._crypto, service._audit)
    assert not rotated.active_references(AGENT.hospital_id, "face")
    with sf() as session:
        assert not rotated.eligible(session, AGENT.hospital_id, old.patient_id, summary=True)
    new = _enroll(rotated)
    assert [r["patient_id"] for r in rotated.active_references(AGENT.hospital_id, "face")] == [new.patient_id]


def test_pas_de_conservation_des_alertes_sans_accord(svc):
    from dataclasses import replace

    from backend.app.db.models import MedicalSummary

    service, sf = svc
    res = service.enroll_patient(AGENT, captures={"face": _vec(512, 1)},
                                 consent=replace(CONSENT, summary=False),
                                 medical_summary=SummaryInput(blood_group="O+"))
    with sf() as session:
        assert session.get(MedicalSummary, res.patient_id) is None
        assert service.eligible(session, AGENT.hospital_id, res.patient_id)
        assert not service.eligible(session, AGENT.hospital_id, res.patient_id, summary=True)
