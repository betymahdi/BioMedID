"""Parcours d'urgence complet UC-02 (§4.5) — vecteurs SYNTHÉTIQUES étiquetés.

Prouve le CRITÈRE E4 : enrôlement → urgence justifiée → médecin autorise →
agent effectue le 1:N → candidat **non confirmé** / non concluant / désaccord /
ambigu → 2e décision distincte du médecin pour le résumé → audit. Aucun soin
bloqué ; sans correspondance : identité temporaire. §3.b : une mauvaise capture
ne consomme pas l'autorisation.
"""
from __future__ import annotations

import time

import numpy as np
import pytest

from backend.app.biohash.config import BioHashSettings
from backend.app.db.base import open_app_db
from backend.app.db.models import Patient
from backend.app.emergency.service import (
    OUTCOME_CANDIDATE,
    OUTCOME_DISAGREEMENT,
    OUTCOME_INCONCLUSIVE,
    EmergencyService,
)
from backend.app.enrollment.service import ConsentInput, EnrollmentService, SummaryInput
from backend.app.security.access import SecurityServices
from backend.app.security.authorizations import SummaryAccessError
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.errors import InputValidationError, SearchNotAuthorizedError
from backend.app.security.models import Actor
from backend.app.security.rbac import Role

ENR = Actor(staff_id="STF_enr", role=Role.ENROLLMENT_AGENT, mfa_satisfied=True, hospital_id="HOP_CASA")
AGENT = Actor(staff_id="STF_ag", role=Role.EMERGENCY_AGENT, mfa_satisfied=True, hospital_id="HOP_CASA")
DOCTOR = Actor(staff_id="STF_doc", role=Role.DOCTOR, mfa_satisfied=True, hospital_id="HOP_CASA")
CONSENT = ConsentInput(granted=True, notice_version="v1", emergency=True, summary=True,
                       informed=True, identity_checked=True)


def _vec(dim, seed):
    v = np.random.default_rng(seed).standard_normal(dim)
    return v / np.linalg.norm(v)


class Ctx:
    def __init__(self):
        sec = SecuritySettings.for_testing()
        self.sec_conn = open_security_db(":memory:")
        self.sec_conn.execute(
            "INSERT INTO staff (staff_id, role, hospital_id, password_hash, mfa_secret_encrypted, status) "
            "VALUES ('STF_doc','doctor','HOP_CASA','h',?,'active')", (b"x",))
        self.sec_conn.commit()
        self.services = SecurityServices.build(self.sec_conn, sec)
        self.biohash = BioHashSettings.from_key(b"K" * 32, hospital_id="HOP_CASA")
        self.sf = open_app_db(":memory:")
        self.enroll_service = EnrollmentService(self.sf, self.biohash, self.services.crypto, self.services.audit)
        self.emergency = EmergencyService(self.services, self.biohash, self.enroll_service, self.sf)
        self.vectors = {}

    def enroll(self, pid_seed, *, both=True, vital=""):
        caps = {"face": _vec(512, pid_seed)}
        if both:
            caps["fingerprint"] = _vec(640, pid_seed + 1000)
        res = self.enroll_service.enroll_patient(
            ENR, captures=caps, consent=CONSENT, medical_summary=SummaryInput(vital_alerts=vital))
        self.vectors[res.patient_id] = caps
        return res.patient_id

    def authorize(self, case_id, *, now):
        self.emergency.open_case(AGENT, case_id)
        return self.services.authz.create_search_authorization(
            DOCTOR, case_id, "urgence vitale", agent_id="STF_ag", attested=True, hospital_id="HOP_CASA", now=now)


@pytest.fixture()
def ctx():
    return Ctx()


# --- Correspondance : candidat NON CONFIRMÉ ---
def test_candidat_non_confirme(ctx):
    now = time.time()
    pid = ctx.enroll(1, vital="allergie pénicilline")
    ctx.enroll(2)
    ctx.enroll(3)
    auth = ctx.authorize("CASE_1", now=now)
    res = ctx.emergency.run_emergency_search(
        AGENT, case_id="CASE_1", authorization_id=auth,
        query_captures=ctx.vectors[pid], nonce="n1", timestamp=now, now=now)
    assert res.decision == "candidate"
    assert res.outcome == OUTCOME_CANDIDATE
    assert res.identity_status == "unconfirmed"
    assert res.candidate_id == pid
    assert res.mode == "multimodal"

    # 2e décision distincte du médecin : accès résumé (provenance vérifiée).
    grant = ctx.services.authz.request_summary_access(DOCTOR, "CASE_1", pid, reason="corr. forte", now=now)
    summary = ctx.emergency.read_summary(DOCTOR, "CASE_1", pid, grant, now=now)
    assert summary["vital_alerts"] == "allergie pénicilline"
    assert summary["identity_status"] == "unconfirmed"
    assert ctx.services.audit.verify_audit_chain() is True


# --- Personne non enrôlée : NON CONCLUANT + identité temporaire ---
def test_non_concluant_identite_temporaire(ctx):
    now = time.time()
    ctx.enroll(1)
    ctx.enroll(2)
    auth = ctx.authorize("CASE_U", now=now)
    unknown = {"face": _vec(512, 999), "fingerprint": _vec(640, 998)}
    res = ctx.emergency.run_emergency_search(
        AGENT, case_id="CASE_U", authorization_id=auth,
        query_captures=unknown, nonce="nu", timestamp=now, now=now)
    assert res.decision == "inconclusive"
    assert res.outcome == OUTCOME_INCONCLUSIVE
    assert res.candidate_id is None
    assert res.temporary_identity_id is not None  # identité temporaire créée


# --- Désaccord des modalités ---
def test_desaccord_des_modalites(ctx):
    now = time.time()
    pid_a = ctx.enroll(1)
    pid_b = ctx.enroll(2)
    ctx.enroll(3)
    auth = ctx.authorize("CASE_D", now=now)
    # Visage = A, empreinte = B -> désaccord.
    mixed = {"face": ctx.vectors[pid_a]["face"], "fingerprint": ctx.vectors[pid_b]["fingerprint"]}
    res = ctx.emergency.run_emergency_search(
        AGENT, case_id="CASE_D", authorization_id=auth,
        query_captures=mixed, nonce="nd", timestamp=now, now=now)
    assert res.outcome == OUTCOME_DISAGREEMENT
    assert res.reason_code == "MODALITY_DISAGREEMENT"
    assert res.candidate_id is None


# --- Mode dégradé : une seule modalité ---
def test_mode_degrade_une_modalite(ctx):
    now = time.time()
    pid = ctx.enroll(1)
    ctx.enroll(2)
    auth = ctx.authorize("CASE_DEG", now=now)
    res = ctx.emergency.run_emergency_search(
        AGENT, case_id="CASE_DEG", authorization_id=auth,
        query_captures={"face": ctx.vectors[pid]["face"]}, degraded_reason="Empreinte indisponible", nonce="ndeg", timestamp=now, now=now)
    assert res.mode == "degraded"
    assert res.used_modalities == ["face"]
    assert res.candidate_id == pid
    assert any("dégradé" in note for note in res.quality_notes)


# --- §3.b : une mauvaise capture ne consomme pas l'autorisation ---
def test_mauvaise_capture_ne_consomme_pas(ctx):
    now = time.time()
    ctx.enroll(1)
    auth = ctx.authorize("CASE_Q", now=now)
    # Vecteur visage de mauvaise dimension -> capture non exploitable.
    with pytest.raises(InputValidationError):
        ctx.emergency.run_emergency_search(
            AGENT, case_id="CASE_Q", authorization_id=auth,
            query_captures={"face": np.zeros(10)}, nonce="nq", timestamp=now, now=now)
    # L'autorisation est toujours ACTIVE (non consommée) : une bonne capture réussit.
    row = ctx.sec_conn.execute(
        "SELECT status FROM search_authorizations WHERE authorization_id=?", (auth,)).fetchone()
    assert row["status"] == "active"


# --- Séparation : agent non désigné refusé ---
def test_agent_non_designe_refuse(ctx):
    now = time.time()
    ctx.enroll(1)
    auth = ctx.authorize("CASE_X", now=now)
    other = Actor(staff_id="STF_other", role=Role.EMERGENCY_AGENT, mfa_satisfied=True, hospital_id="HOP_CASA")
    with pytest.raises(SearchNotAuthorizedError):
        ctx.emergency.run_emergency_search(
            other, case_id="CASE_X", authorization_id=auth,
            query_captures={"face": _vec(512, 1), "fingerprint": _vec(640, 1001)},
            nonce="nx", timestamp=now, now=now)


# --- Cohérence provenance : candidat dont le patient n'est plus ACTIF ---
def test_candidat_patient_suspendu_retrograde_avant_provenance(ctx):
    """État incohérent (patient suspendu mais référence encore active) : la
    recherche doit **rétrograder en non concluant AVANT** d'écrire la provenance,
    sinon l'accès résumé pourrait viser un candidat invalide."""
    now = time.time()
    pid = ctx.enroll(1, vital="allergie")
    ctx.enroll(2)
    ctx.enroll(3)
    # Suspendre le patient sans toucher à sa référence biométrique (reste active).
    with ctx.sf() as session:
        patient = session.get(Patient, pid)
        patient.status = "suspended"
        session.commit()

    auth = ctx.authorize("CASE_S", now=now)
    res = ctx.emergency.run_emergency_search(
        AGENT, case_id="CASE_S", authorization_id=auth,
        query_captures=ctx.vectors[pid], nonce="ns", timestamp=now, now=now)
    # Rétrogradé : aucun candidat, identité temporaire, non concluant.
    assert res.candidate_id is None
    assert res.decision == "inconclusive"
    assert res.outcome == OUTCOME_INCONCLUSIVE
    assert res.temporary_identity_id is not None
    # Provenance cohérente : l'accès résumé est REFUSÉ (pas de candidat confirmé).
    with pytest.raises(SummaryAccessError):
        ctx.services.authz.request_summary_access(DOCTOR, "CASE_S", pid, reason="x", now=now)


# --- Alternative non biométrique : saisie manuelle par le médecin ---
def test_identite_temporaire_manuelle(ctx):
    ctx.emergency.open_case(AGENT, "CASE_M")
    temp_id = ctx.emergency.set_manual_identity(DOCTOR, "CASE_M", label="Inconnu n°7", notes="brun, 1m80")
    assert temp_id.startswith("TMP_")


def test_pas_de_recherche_sans_accord_specifique(ctx):
    from dataclasses import replace
    ctx.enroll_service.enroll_patient(ENR, captures={"face": _vec(512, 7)},
                                      consent=replace(CONSENT, emergency=False))
    assert not ctx.enroll_service.active_references(AGENT.hospital_id, "face")


@pytest.mark.parametrize("action", ["retrait", "opposition", "sans_accord", "nouveau_resultat"])
def test_reverifier_avant_lecture(ctx, action):
    from dataclasses import replace

    from backend.app.security.authorizations import SummaryAccessError

    now = time.time()
    case = "CAS_33"
    pid = ctx.enroll_service.enroll_patient(
        ENR, captures={"face": _vec(512, 33)},
        consent=replace(CONSENT, summary=action != "sans_accord")).patient_id
    auth = ctx.authorize(case, now=now)
    query = {"case_id": case, "query_captures": {"face": _vec(512, 33)},
                 "degraded_reason": "Simulation", "timestamp": now, "now": now}
    result = ctx.emergency.run_emergency_search(AGENT, authorization_id=auth, nonce="one", **query)
    assert result.candidate_id == pid
    if action == "sans_accord":
        with pytest.raises(SummaryAccessError):
            ctx.services.authz.request_summary_access(DOCTOR, case, pid, reason="test")
        return
    grant = ctx.services.authz.request_summary_access(DOCTOR, case, pid, reason="test")
    if action == "retrait":
        ctx.enroll_service.revoke_consent(ENR, pid)
    elif action == "opposition":
        ctx.emergency.record_followup(DOCTOR, case, opposed=True)
    else:
        new = ctx.services.authz.create_search_authorization(
            DOCTOR, case, "test", agent_id=AGENT.staff_id, hospital_id=AGENT.hospital_id, attested=True)
        ctx.emergency.run_emergency_search(AGENT, authorization_id=new, nonce="two", **query)
    with pytest.raises(SummaryAccessError):
        ctx.emergency.read_summary(DOCTOR, case, pid, grant)


def test_meilleur_visage_hors_intersection_ne_donne_pas_de_faux_candidat(ctx):
    decision, patient, reason, *_ = ctx.emergency._decide({
        "face": {"A": 0.98, "B": 0.91}, "fingerprint": {"B": 0.99},
    })
    assert (decision, patient, reason) == ("inconclusive", None, "MODALITY_DISAGREEMENT")


def test_expiration_du_resultat_et_du_droit_de_lecture(ctx, monkeypatch):
    from backend.app.security.authorizations import (
        RESULT_TTL_SECONDS,
        SummaryAccessError,
    )

    started = time.time()
    pid = ctx.enroll(16)
    auth = ctx.authorize("C16", now=started)
    ctx.emergency.run_emergency_search(AGENT, case_id="C16", authorization_id=auth,
                                       query_captures=ctx.vectors[pid], nonce="x16",
                                       timestamp=started, now=started)
    expiry = started + RESULT_TTL_SECONDS
    grant = ctx.services.authz.request_summary_access(DOCTOR, "C16", pid, reason="test", now=expiry-1)
    monkeypatch.setattr(time, "time", lambda: expiry)
    assert ctx.emergency.get_case(DOCTOR, "C16").candidate_id is None
    with pytest.raises(SummaryAccessError):
        ctx.emergency.read_summary(DOCTOR, "C16", pid, grant)
    with pytest.raises(SummaryAccessError):
        ctx.services.authz.request_summary_access(DOCTOR, "C16", pid, reason="test")
    ctx.emergency.record_followup(DOCTOR, "C16", opposed=True)
    assert ctx.emergency.get_case(AGENT, "C16").status == "opposed"
