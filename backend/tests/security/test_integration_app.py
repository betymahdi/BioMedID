"""S9 — Intégration : mini-app FastAPI de test (SEC-13, SEC-14, EF-19).

Tests T25, T26, T27, T29 + parcours complet + anti-rejeu + lecture audit.
Le moteur biométrique est **mocké** : on prouve notamment qu'il n'est jamais
appelé sans autorisation valide (T27). Un test utilise la vraie chaîne E3
(visage seul, sans torch) pour démontrer le passage de relais réel.
"""
# Pas de `from __future__ import annotations` : les routes FastAPI de test
# utilisent des `Annotated[..., Depends(...)]` en portée locale.
import os
import time
from typing import Annotated

import pyotp
import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel

from backend.app.security.access import SecurityServices, run_authorized_search
from backend.app.security.auth import create_staff_account
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.deps import SecurityDeps, install_exception_handlers
from backend.app.security.models import Actor
from backend.app.security.rbac import Role
from backend.app.security.router import build_security_router

PASSWORD = "Correct-Horse-42"


class SearchBody(BaseModel):
    case_id: str
    gallery_id: str
    authorization_id: str


class _InboxStub:
    """Politique de dossiers minimale pour les tests E2 : la boîte « À autoriser »
    reflète les demandes pending de la couche E2 ; les autres contrôles de
    dossier (E4) ne sont pas exercés ici."""

    def __init__(self, services: SecurityServices):
        self._services = services

    def check_assignment(self, doctor: Actor, case_id: str, agent_id: str) -> None:
        pass

    def require_summary(self, doctor: Actor, case_id: str, candidate_id: str) -> None:
        pass

    def authorization_inbox(self, doctor: Actor) -> list[dict]:
        return self._services.authz.list_pending_requests(doctor)

    def approve_authorization(self, doctor: Actor, case_id: str, *, doctor_notes: str = "") -> str:
        return self._services.authz.approve_authorization_request(
            doctor, case_id, medical_reason=doctor_notes or "urgence vitale", attested=True)


def _open_pending(ctx, case_id: str, *, agent_id: str = "STF_emergency_agent") -> None:
    """Crée la demande PENDING qu'un agent génère à l'ouverture d'un dossier."""
    agent = Actor(staff_id=agent_id, role=Role.EMERGENCY_AGENT, mfa_satisfied=True)
    ctx["services"].authz.create_authorization_request(agent, case_id, hospital_id="HOP_DEMO")


def _resolve_auth(ctx, case_id: str, *, agent_id: str = "STF_emergency_agent") -> str:
    """Résout, côté serveur, l'identifiant jamais exposé au client."""
    agent = Actor(staff_id=agent_id, role=Role.EMERGENCY_AGENT, mfa_satisfied=True)
    return ctx["services"].authz.active_authorization_for(case_id, agent)


@pytest.fixture()
def app_ctx():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    services = SecurityServices.build(conn, settings)
    deps = SecurityDeps(services)

    secrets = {}
    for role in Role:
        staff_id = f"STF_{role.value}"
        secrets[role] = create_staff_account(conn, settings, staff_id=staff_id, role=role, password=PASSWORD)

    # Références chiffrées (PAT_001 active, PAT_002 suspendue -> exclue du 1:N).
    enc_records = [
        {**services.crypto.encrypt_template(os.urandom(2048), patient_id="PAT_001", modality="face",
                                            template_format="float32-l2-512-v1", engine_version="2.6.0"),
         "patient_id": "PAT_001", "modality": "face", "template_format": "float32-l2-512-v1",
         "engine_version": "2.6.0", "status": "active"},
        {**services.crypto.encrypt_template(os.urandom(2048), patient_id="PAT_002", modality="face",
                                            template_format="float32-l2-512-v1", engine_version="2.6.0"),
         "patient_id": "PAT_002", "modality": "face", "template_format": "float32-l2-512-v1",
         "engine_version": "2.6.0", "status": "suspended"},
    ]

    engine_calls = []

    def mock_engine(**kwargs):
        engine_calls.append(kwargs)
        return {
            "schema_version": "1.0", "case_id": kwargs["case_id"],
            "authorization_id": kwargs["authorization_id"], "decision": "candidate",
            "candidate_id": "PAT_001", "identity_status": "unconfirmed",
            "mode": "degraded", "reason_code": None,
        }

    app = FastAPI()
    install_exception_handlers(app)
    # Base E4 absente de ce test unitaire E2 : une politique minimale expose la
    # boîte « À autoriser » (demandes pending) à partir de la couche E2.
    app.include_router(build_security_router(services, _InboxStub(services)))

    # Route de recherche propre au TEST (chez E4 en vrai) : branche la brique E2.
    @app.post("/emergencies/search")
    def search(body: SearchBody, request: Request,
               actor: Annotated[Actor, Depends(deps.require_mfa())]) -> dict:
        return run_authorized_search(
            services, agent=actor, case_id=body.case_id, gallery_id=body.gallery_id,
            authorization_id=body.authorization_id,
            nonce=request.headers.get("X-Request-Id", ""),
            timestamp=float(request.headers.get("X-Timestamp", "0")),
            encrypted_records=enc_records, engine_runner=mock_engine,
        )

    client = TestClient(app)
    return {"client": client, "services": services, "secrets": secrets,
            "engine_calls": engine_calls, "enc_records": enc_records, "deps": deps, "app": app}


_nonce_counter = {"n": 0}


def _headers(token: str, *, nonce: str | None = None, ts: float | None = None) -> dict:
    _nonce_counter["n"] += 1
    return {
        "Authorization": f"Bearer {token}",
        "X-Request-Id": nonce or f"nonce-{_nonce_counter['n']}-{time.time()}",
        "X-Timestamp": str(ts if ts is not None else time.time()),
    }


def _login(ctx, role: Role) -> str:
    client = ctx["client"]
    staff_id = f"STF_{role.value}"
    r1 = client.post("/auth/login", json={"staff_id": staff_id, "password": PASSWORD})
    assert r1.status_code == 200, r1.text
    partial = r1.json()["partial_token"]
    code = pyotp.TOTP(ctx["secrets"][role]).now()
    r2 = client.post("/auth/mfa/verify", headers={"Authorization": f"Bearer {partial}"}, json={"code": code})
    assert r2.status_code == 200, r2.text
    return r2.json()["token"]


# ---------------------------------------------------------------------------
# Parcours complet (CRITÈRE E2)
# ---------------------------------------------------------------------------
def _decision(ctx, case_id):
    # §2 : plus aucun agent_id ni identifiant d'autorisation saisi ; précisions
    # médecin facultatives (doctor_notes).
    return {"case_id": case_id, "doctor_notes": "urgence vitale",
            "identity_unknown": True, "care_necessary": True,
            "code": pyotp.TOTP(ctx["secrets"][Role.DOCTOR]).at(time.time(), counter_offset=1)}


def test_parcours_complet(app_ctx):
    client = app_ctx["client"]
    doctor = _login(app_ctx, Role.DOCTOR)
    agent = _login(app_ctx, Role.EMERGENCY_AGENT)
    _open_pending(app_ctx, "CASE_1")

    # Décision 1 : le médecin approuve la demande du dossier (identifiant jamais exposé).
    r = client.post("/emergencies/authorizations", headers=_headers(doctor),
                    json=_decision(app_ctx, "CASE_1"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    assert "authorization_id" not in r.json()
    auth_id = _resolve_auth(app_ctx, "CASE_1")  # résolu côté serveur

    # L'agent cherche (moteur mocké).
    r = client.post("/emergencies/search", headers=_headers(agent),
                    json={"case_id": "CASE_1", "gallery_id": "GAL_1", "authorization_id": auth_id})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["identity_status"] == "unconfirmed"
    assert body["candidate_id"] == "PAT_001"
    assert len(app_ctx["engine_calls"]) == 1
    # Seule la référence ACTIVE a été déchiffrée (PAT_002 suspendue exclue).
    refs = app_ctx["engine_calls"][0]["active_references"]
    assert [x["patient_id"] for x in refs] == ["PAT_001"]

    # Décision 2 : le médecin demande l'accès au résumé.
    r = client.post("/emergencies/CASE_1/summary-access", headers=_headers(doctor),
                    json={"candidate_id": "PAT_001", "decision": "candidate", "reason": "corr. forte"})
    assert r.status_code == 200, r.text
    assert r.json()["identity_status"] == "unconfirmed"

    # Audit : chaîne intacte, deux décisions médicales présentes.
    assert app_ctx["services"].audit.verify_audit_chain() is True
    auditor = _login(app_ctx, Role.AUDITOR)
    r = client.get("/audit/events", headers=_headers(auditor))
    actions = [e["action"] for e in r.json()["events"]]
    assert "authorization_requested" in actions
    assert "authorization_activated" in actions
    assert "summary_access_granted" in actions


# ---------------------------------------------------------------------------
# T27 : recherche sans autorisation -> refus AVANT le moteur
# ---------------------------------------------------------------------------
def test_recherche_sans_autorisation_moteur_jamais_appele(app_ctx):
    client = app_ctx["client"]
    agent = _login(app_ctx, Role.EMERGENCY_AGENT)
    r = client.post("/emergencies/search", headers=_headers(agent),
                    json={"case_id": "CASE_1", "gallery_id": "GAL_1", "authorization_id": "AUTH_bidon"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "SEARCH_NOT_AUTHORIZED"
    assert app_ctx["engine_calls"] == []  # le moteur n'a JAMAIS été appelé


# ---------------------------------------------------------------------------
# T26 : séparation des rôles via l'API
# ---------------------------------------------------------------------------
def test_agent_ne_peut_pas_autoriser(app_ctx):
    client = app_ctx["client"]
    agent = _login(app_ctx, Role.EMERGENCY_AGENT)
    r = client.post("/emergencies/authorizations", headers=_headers(agent),
                    json={"case_id": "CASE_1", "medical_reason": "x"})
    assert r.status_code == 403


def test_agent_ne_peut_pas_ouvrir_resume(app_ctx):
    client = app_ctx["client"]
    agent = _login(app_ctx, Role.EMERGENCY_AGENT)
    r = client.post("/emergencies/CASE_1/summary-access", headers=_headers(agent),
                    json={"candidate_id": "PAT_001", "decision": "candidate", "reason": "x"})
    assert r.status_code == 403


def test_medecin_resume_sans_candidat_refuse(app_ctx):
    client = app_ctx["client"]
    doctor = _login(app_ctx, Role.DOCTOR)
    r = client.post("/emergencies/CASE_1/summary-access", headers=_headers(doctor),
                    json={"candidate_id": "PAT_001", "decision": "inconclusive", "reason": "x"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "SUMMARY_ACCESS_DENIED"


def test_admin_ne_lit_pas_le_resume_ni_l_audit(app_ctx):
    client = app_ctx["client"]
    admin = _login(app_ctx, Role.ADMIN)
    # L'admin n'a aucun droit médical.
    r = client.post("/emergencies/CASE_1/summary-access", headers=_headers(admin),
                    json={"candidate_id": "PAT_001", "decision": "candidate", "reason": "x"})
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# T12 : lecture de l'audit réservée à l'auditeur
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("role", [Role.DOCTOR, Role.EMERGENCY_AGENT, Role.ADMIN, Role.ENROLLMENT_AGENT])
def test_audit_interdit_hors_auditeur(app_ctx, role):
    client = app_ctx["client"]
    token = _login(app_ctx, role)
    r = client.get("/audit/events", headers=_headers(token))
    assert r.status_code == 403


def test_auditeur_lit_l_audit(app_ctx):
    client = app_ctx["client"]
    auditor = _login(app_ctx, Role.AUDITOR)
    r = client.get("/audit/events", headers=_headers(auditor))
    assert r.status_code == 200
    assert isinstance(r.json()["events"], list)


# ---------------------------------------------------------------------------
# T25 : chaque route protégée refuse les rôles non autorisés
# ---------------------------------------------------------------------------
def test_staff_status_admin_seulement(app_ctx):
    client = app_ctx["client"]
    admin = _login(app_ctx, Role.ADMIN)
    doctor = _login(app_ctx, Role.DOCTOR)
    # Un médecin ne gère pas les comptes -> 403.
    r_ko = client.patch("/staff/STF_auditor/status", headers=_headers(doctor), json={"status": "suspended"})
    assert r_ko.status_code == 403
    # L'admin peut suspendre un compte (cible non connectée) -> 200.
    r_ok = client.patch("/staff/STF_enrollment_agent/status", headers=_headers(admin), json={"status": "suspended"})
    assert r_ok.status_code == 200


# ---------------------------------------------------------------------------
# MFA et anti-rejeu via l'API
# ---------------------------------------------------------------------------
def test_jeton_partiel_refuse_sur_route_protegee(app_ctx):
    client = app_ctx["client"]
    r1 = client.post("/auth/login", json={"staff_id": "STF_doctor", "password": PASSWORD})
    partial = r1.json()["partial_token"]
    r = client.post("/emergencies/authorizations", headers=_headers(partial),
                    json={"case_id": "CASE_1", "medical_reason": "x"})
    assert r.status_code == 401  # MFA non satisfait


def test_nonce_rejoue_sur_autorisation(app_ctx):
    client = app_ctx["client"]
    doctor = _login(app_ctx, Role.DOCTOR)
    _open_pending(app_ctx, "CASE_1")
    headers = _headers(doctor, nonce="fixe-123")
    r1 = client.post("/emergencies/authorizations", headers=headers,
                     json=_decision(app_ctx, "CASE_1"))
    assert r1.status_code == 200
    r2 = client.post("/emergencies/authorizations", headers=headers,
                     json=_decision(app_ctx, "CASE_1"))
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "REPLAY_DETECTED"


# ---------------------------------------------------------------------------
# Passage de relais réel vers E3 (visage seul, sans torch)
# ---------------------------------------------------------------------------
def test_handoff_reel_vers_e3(app_ctx):
    """Démontre la vraie chaîne de fusion/décision E3 après autorisation.

    On construit directement le contrat ``ModalityScores`` (module fusion, sans
    ``torch``) : l'extraction FaceNet n'est pas exécutée ici, mais la décision et
    la réponse API réelles d'E3 le sont, et renvoient bien 'unconfirmed'.
    """
    pytest.importorskip("backend.app.fusion.service")
    from backend.app.fusion.api_response import build_api_response
    from backend.app.fusion.contracts import ModalityScores
    from backend.app.fusion.service import run_biometric_service

    services = app_ctx["services"]
    deps = app_ctx["deps"]

    def real_engine(**kwargs):
        # Scores synthétiques par référence active (pas d'extraction torch ici).
        face_batch = ModalityScores(
            case_id=kwargs["case_id"], gallery_id=kwargs["gallery_id"], modality="face",
            engine_name="facenet-pytorch", engine_version="2.6.0",
            score_type="cosine_similarity", higher_is_better=True,
            scores={"PAT_001": 0.92, "PAT_002": 0.21},
        )
        result = run_biometric_service(case_id=kwargs["case_id"], gallery_id=kwargs["gallery_id"], face_batch=face_batch)
        return build_api_response(result, authorization_id=kwargs["authorization_id"])

    app2 = FastAPI()
    install_exception_handlers(app2)

    @app2.post("/emergencies/search")
    def search(body: SearchBody, request: Request,
               actor: Annotated[Actor, Depends(deps.require_mfa())]) -> dict:
        return run_authorized_search(
            services, agent=actor, case_id=body.case_id, gallery_id=body.gallery_id,
            authorization_id=body.authorization_id,
            nonce=request.headers.get("X-Request-Id", ""),
            timestamp=float(request.headers.get("X-Timestamp", "0")),
            encrypted_records=app_ctx["enc_records"], engine_runner=real_engine,
        )

    client2 = TestClient(app2)
    doctor = _login(app_ctx, Role.DOCTOR)
    agent = _login(app_ctx, Role.EMERGENCY_AGENT)
    _open_pending(app_ctx, "CASE_9")
    approved = app_ctx["client"].post(
        "/emergencies/authorizations", headers=_headers(doctor), json=_decision(app_ctx, "CASE_9"))
    assert approved.status_code == 200, approved.text
    auth_id = _resolve_auth(app_ctx, "CASE_9")

    r = client2.post("/emergencies/search", headers=_headers(agent),
                     json={"case_id": "CASE_9", "gallery_id": "GAL_9", "authorization_id": auth_id})
    assert r.status_code == 200, r.text
    assert r.json()["identity_status"] == "unconfirmed"
