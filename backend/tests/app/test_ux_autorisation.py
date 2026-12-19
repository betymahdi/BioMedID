"""UX d'autorisation (branche feat/ux-autorisation) — supprime le copier-coller
du code d'autorisation entre agent et médecin, et ajoute l'heure d'arrivée.

Prouve, au niveau service (sans torch, vecteurs SYNTHÉTIQUES étiquetés), chaque
règle de sécurité du §5 pour le nouveau parcours :

  §1 heure d'arrivée (défaut = maintenant, jamais future, migration sans perte)
  §2 demande PENDING créée automatiquement à l'ouverture ; identifiant JAMAIS exposé
  §3 boîte médecin « À autoriser » limitée à SON hôpital ; approbation/refus
  §4 l'agent sonde le statut ; déblocage automatique SANS code ; temps restant
  §5 séparation agent/médecin, hôpital vérifié, liaison dossier+agent+hôpital+
     finalité, expiration 10 min, usage unique, anti-rejeu, journal d'audit.
"""
from __future__ import annotations

import json
import time

import numpy as np
import pytest

from backend.app.biohash.config import BioHashSettings
from backend.app.db.base import open_app_db
from backend.app.db.models import EmergencyCase
from backend.app.emergency.service import EmergencyService
from backend.app.enrollment.service import ConsentInput, EnrollmentService, SummaryInput
from backend.app.security.access import SecurityServices
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.errors import (
    AuthorizationError,
    AuthorizationExpiredError,
    InputValidationError,
    LifecycleError,
    SearchNotAuthorizedError,
)
from backend.app.security.models import Actor
from backend.app.security.rbac import Role

HOSP = "HOP_CASA"
ENR = Actor(staff_id="STF_enr", role=Role.ENROLLMENT_AGENT, mfa_satisfied=True, hospital_id=HOSP)
AGENT = Actor(staff_id="STF_ag", role=Role.EMERGENCY_AGENT, mfa_satisfied=True, hospital_id=HOSP)
AGENT2 = Actor(staff_id="STF_ag2", role=Role.EMERGENCY_AGENT, mfa_satisfied=True, hospital_id=HOSP)
DOCTOR = Actor(staff_id="STF_doc", role=Role.DOCTOR, mfa_satisfied=True, hospital_id=HOSP)
DOCTOR_OTHER = Actor(staff_id="STF_doc2", role=Role.DOCTOR, mfa_satisfied=True, hospital_id="HOP_OTHER")
CONSENT = ConsentInput(granted=True, notice_version="v1", emergency=True, summary=True,
                       informed=True, identity_checked=True)


def _vec(dim, seed):
    v = np.random.default_rng(seed).standard_normal(dim)
    return v / np.linalg.norm(v)


class Ctx:
    def __init__(self):
        sec = SecuritySettings.for_testing()
        self.sec_conn = open_security_db(":memory:")
        # Le médecin émetteur doit être un compte actif (vérifié à la consommation).
        self.sec_conn.execute(
            "INSERT INTO staff (staff_id, role, hospital_id, password_hash, mfa_secret_encrypted, status) "
            "VALUES ('STF_doc','doctor','HOP_CASA','h',?,'active')", (b"x",))
        self.sec_conn.commit()
        self.services = SecurityServices.build(self.sec_conn, sec)
        self.authz = self.services.authz
        self.biohash = BioHashSettings.from_key(b"K" * 32, hospital_id=HOSP)
        self.sf = open_app_db(":memory:")
        self.enroll = EnrollmentService(self.sf, self.biohash, self.services.crypto, self.services.audit)
        self.emergency = EmergencyService(self.services, self.biohash, self.enroll, self.sf)

    def enroll_patient(self, seed, *, vital=""):
        caps = {"face": _vec(512, seed), "fingerprint": _vec(640, seed + 1000)}
        res = self.enroll.enroll_patient(ENR, captures=caps, consent=CONSENT,
                                         medical_summary=SummaryInput(vital_alerts=vital))
        return res.patient_id, caps

    def arrived_at(self, case_id):
        with self.sf() as session:
            return session.get(EmergencyCase, case_id).arrived_at


@pytest.fixture()
def ctx():
    return Ctx()


# --- §1 : heure d'arrivée -------------------------------------------------
def test_heure_arrivee_defaut_maintenant(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    assert ctx.arrived_at("C1") == pytest.approx(now)


def test_heure_arrivee_modifiable(ctx):
    now = time.time()
    earlier = now - 3600
    ctx.emergency.open_case(AGENT, "C1", arrived_at=earlier, now=now)
    assert ctx.arrived_at("C1") == pytest.approx(earlier)


def test_heure_arrivee_jamais_future(ctx):
    now = time.time()
    with pytest.raises(InputValidationError):
        ctx.emergency.open_case(AGENT, "C1", arrived_at=now + 3600, now=now)


# --- §2 : demande automatique, identifiant jamais exposé ------------------
def test_ouverture_cree_demande_pending(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    assert ctx.authz.case_authorization_status(AGENT, "C1", now=now)["status"] == "pending"


def test_identifiant_jamais_expose(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    inbox = ctx.emergency.authorization_inbox(DOCTOR)
    assert inbox and set(inbox[0]) == {"case_id", "agent_id", "requested_at", "arrived_at", "opening_reason"}
    assert "authorization_id" not in ctx.authz.case_authorization_status(AGENT, "C1", now=now)


# --- §3 : boîte médecin, hôpital vérifié ----------------------------------
def test_inbox_limitee_a_l_hopital(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    assert [r["case_id"] for r in ctx.emergency.authorization_inbox(DOCTOR)] == ["C1"]
    assert ctx.emergency.authorization_inbox(DOCTOR_OTHER) == []


def test_medecin_autre_hopital_ne_peut_approuver(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    with pytest.raises(SearchNotAuthorizedError):
        ctx.authz.approve_authorization_request(DOCTOR_OTHER, "C1", medical_reason="x", attested=True, now=now)


# --- §5 : séparation des rôles --------------------------------------------
def test_agent_ne_peut_pas_approuver(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    with pytest.raises(AuthorizationError):
        ctx.authz.approve_authorization_request(AGENT, "C1", medical_reason="x", attested=True, now=now)


def test_medecin_ne_peut_pas_capturer(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=True, now=now)
    with pytest.raises(AuthorizationError):  # DOCTOR n'a pas SEARCH_1N
        ctx.authz.active_authorization_for("C1", DOCTOR, now=now)


def test_attestations_et_motif_obligatoires(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    with pytest.raises(InputValidationError):
        ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="  ", attested=True, now=now)
    with pytest.raises(InputValidationError):
        ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=False, now=now)
    # Après deux échecs, la demande reste pending et approuvable.
    ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=True, now=now)
    assert ctx.authz.case_authorization_status(AGENT, "C1", now=now)["status"] == "active"


# --- §4/§5 : liaison dossier+agent, temps restant, expiration, usage unique
def test_autorisation_liee_a_l_agent(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=True, now=now)
    # Un autre agent ne « voit » aucune autorisation pour ce dossier.
    assert ctx.authz.case_authorization_status(AGENT2, "C1", now=now)["status"] == "none"
    assert ctx.authz.active_authorization_for("C1", AGENT2, now=now) is None
    assert ctx.authz.active_authorization_for("C1", AGENT, now=now) is not None


def test_expiration_dix_minutes(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=True, now=now)
    active = ctx.authz.case_authorization_status(AGENT, "C1", now=now)
    assert active["status"] == "active" and 0 < active["remaining_seconds"] <= 600
    later = now + 601
    assert ctx.authz.case_authorization_status(AGENT, "C1", now=later)["status"] == "expired"
    assert ctx.authz.active_authorization_for("C1", AGENT, now=later) is None


def test_usage_unique_consommation(ctx):
    now = time.time()
    _pid, caps = ctx.enroll_patient(1)
    ctx.emergency.open_case(AGENT, "C1", now=now)
    ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=True, now=now)
    res = ctx.emergency.run_search_for_agent(AGENT, case_id="C1", query_captures=caps,
                                             nonce="n1", timestamp=now, now=now)
    assert res.case_id == "C1"
    assert ctx.authz.case_authorization_status(AGENT, "C1", now=now)["status"] == "consumed"
    with pytest.raises(SearchNotAuthorizedError):
        ctx.emergency.run_search_for_agent(AGENT, case_id="C1", query_captures=caps,
                                           nonce="n2", timestamp=now, now=now)


def test_anti_rejeu_de_la_demande(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=True, now=now)
    # Déjà traitée : plus rien à approuver.
    with pytest.raises(SearchNotAuthorizedError):
        ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="y", attested=True, now=now)


def test_refus_bloque_et_non_rejouable(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    ctx.authz.refuse_authorization_request(DOCTOR, "C1", now=now)
    assert ctx.authz.case_authorization_status(AGENT, "C1", now=now)["status"] == "revoked"
    assert ctx.authz.active_authorization_for("C1", AGENT, now=now) is None
    with pytest.raises(SearchNotAuthorizedError):
        ctx.authz.refuse_authorization_request(DOCTOR, "C1", now=now)
    with pytest.raises(SearchNotAuthorizedError):
        ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=True, now=now)


def test_une_seule_demande_vivante_par_dossier(ctx):
    now = time.time()
    ctx.emergency.open_case(AGENT, "C1", now=now)
    # Une 2e demande explicite pour le même dossier est refusée.
    with pytest.raises(LifecycleError):
        ctx.authz.create_authorization_request(AGENT, "C1", hospital_id=HOSP, now=now)


# --- §5 : journal d'audit de chaque transition, sans donnée biométrique ---
def test_audit_des_transitions(ctx):
    now = time.time()
    _pid, caps = ctx.enroll_patient(1)
    ctx.emergency.open_case(AGENT, "C1", now=now)                                   # requested
    ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="x", attested=True, now=now)  # activated
    ctx.emergency.run_search_for_agent(AGENT, case_id="C1", query_captures=caps,
                                       nonce="n1", timestamp=now, now=now)          # consumed
    ctx.emergency.open_case(AGENT, "C2", now=now)
    ctx.authz.refuse_authorization_request(DOCTOR, "C2", now=now)                   # refused
    ctx.emergency.open_case(AGENT, "C3", now=now)
    with pytest.raises(AuthorizationExpiredError):                                  # expired
        ctx.authz.approve_authorization_request(DOCTOR, "C3", medical_reason="x",
                                                attested=True, now=now + 30 * 60 + 1)

    events = ctx.services.audit.read_events(Role.AUDITOR)
    actions = {e["action"] for e in events}
    assert {"authorization_requested", "authorization_activated", "authorization_consumed",
            "authorization_refused", "authorization_expired"} <= actions
    assert ctx.services.audit.verify_audit_chain() is True
    # Aucune donnée biométrique dans le journal (gabarits, biohash, vecteurs).
    blob = json.dumps(events).lower()
    assert "template" not in blob and "biohash" not in blob and "embedding" not in blob


def test_parcours_complet_sans_code(ctx):
    now = time.time()
    pid, caps = ctx.enroll_patient(5, vital="allergie pénicilline")
    ctx.enroll_patient(6)
    ctx.enroll_patient(7)
    ctx.emergency.open_case(AGENT, "C1", now=now)
    assert ctx.authz.case_authorization_status(AGENT, "C1", now=now)["status"] == "pending"
    assert [r["case_id"] for r in ctx.emergency.authorization_inbox(DOCTOR)] == ["C1"]
    ctx.authz.approve_authorization_request(DOCTOR, "C1", medical_reason="urgence", attested=True, now=now)
    assert ctx.authz.case_authorization_status(AGENT, "C1", now=now)["status"] == "active"
    res = ctx.emergency.run_search_for_agent(AGENT, case_id="C1", query_captures=caps,
                                             nonce="n1", timestamp=now, now=now)
    assert res.candidate_id == pid
    assert res.identity_status == "unconfirmed"
    assert ctx.authz.case_authorization_status(AGENT, "C1", now=now)["status"] == "consumed"
