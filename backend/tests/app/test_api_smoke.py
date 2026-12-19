"""Test d'intégration de l'API FastAPI (E4), **sans torch** : parcours complet
visage ABSENT / empreinte présente (mode dégradé).

Prouve le câblage réel : connexion MFA → enrôlement (empreinte) → autorisation
médecin → recherche 1:N d'urgence → candidat non confirmé → 2e décision →
résumé → audit. Images d'empreinte SYNTHÉTIQUES étiquetées.
"""
from __future__ import annotations

import io
import time

import numpy as np
import pyotp
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.api.extractors import BiometricExtractors, FaceEngineUnavailable
from backend.app.api.main import AppContext, create_app
from backend.app.biohash.config import BioHashSettings
from backend.app.db.base import open_app_db
from backend.app.emergency.service import EmergencyService
from backend.app.enrollment.service import EnrollmentService
from backend.app.security.access import SecurityServices
from backend.app.security.auth import create_staff_account
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.rbac import Role

PASSWORD = "Correct-Horse-42"


def _fingerprint_png(seed: int = 1) -> bytes:
    size = 200
    yy, xx = np.mgrid[0:size, 0:size]
    ridges = 0.5 + 0.5 * np.sin(2 * np.pi * 0.1 * (xx * 0.8 + yy * 0.6))
    r = np.hypot(xx - size / 2, yy - size / 2)
    img = np.where(r < size * 0.45, ridges, 0.5)
    arr = (np.clip(img, 0, 1) * 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="L").save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def client_ctx():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    services = SecurityServices.build(conn, settings)
    secrets = {}
    for role in Role:
        secrets[role] = create_staff_account(conn, settings, staff_id=f"STF_{role.value}",
                                              role=role, password=PASSWORD, hospital_id="HOP_DEMO")
    biohash = BioHashSettings.from_key(b"K" * 32, hospital_id="HOP_DEMO")
    sf = open_app_db(":memory:")
    enrollment = EnrollmentService(sf, biohash, services.crypto, services.audit)
    emergency = EmergencyService(services, biohash, enrollment, sf)
    # Moteur visage paresseux, son absence est simulée uniquement dans les tests dédiés.
    ctx = AppContext(services, biohash, enrollment, emergency, BiometricExtractors())
    return TestClient(create_app(ctx)), secrets


_n = {"i": 0}


def _h(token: str) -> dict:
    _n["i"] += 1
    return {"Authorization": f"Bearer {token}", "X-Request-Id": f"n{_n['i']}-{time.time()}",
            "X-Timestamp": str(time.time())}


def _login(client, secrets, role: Role) -> str:
    r1 = client.post("/auth/login", json={"staff_id": f"STF_{role.value}", "password": PASSWORD})
    assert r1.status_code == 200, r1.text
    partial = r1.json()["partial_token"]
    code = pyotp.TOTP(secrets[role]).at(time.time())
    r2 = client.post("/auth/mfa/verify", headers={"Authorization": f"Bearer {partial}"}, json={"code": code})
    assert r2.status_code == 200, r2.text
    return r2.json()["token"]


def _consent(client, token, **overrides):
    data = {"granted": True, "informed": True, "identity_checked": True,
            "notice_version": "v2", "emergency": True, "summary": True, **overrides}
    r = client.post("/patients/consent", headers=_h(token), json=data)
    assert r.status_code == 200, r.text
    return r.json()["patient_id"]


def _missing_engine(self):
    raise FaceEngineUnavailable()


def test_health(client_ctx, monkeypatch):
    monkeypatch.setattr(BiometricExtractors, "_ensure_face_engine", _missing_engine)
    client, _ = client_ctx
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["face_engine"] is False


def test_parcours_api_empreinte_seule(client_ctx):
    client, secrets = client_ctx
    png = _fingerprint_png(1)

    # 1) Enrôlement (empreinte) par l'agent d'enrôlement.
    enr = _login(client, secrets, Role.ENROLLMENT_AGENT)
    r = client.post("/enrollments", headers=_h(enr),
                    data={"patient_id": _consent(client, enr), "vital_alerts": "allergie pénicilline"},
                    files={"fingerprint": ("f.png", png, "image/png")})
    assert r.status_code == 200, r.text
    patient_id = r.json()["patient_id"]
    assert r.json()["modalities"] == ["fingerprint"]

    agent = _login(client, secrets, Role.EMERGENCY_AGENT)
    opened = client.post("/emergencies", headers=_h(agent),
                         json={"opening_reason": "patient inconscient"})
    assert opened.status_code == 200, opened.text
    case_id = opened.json()["case_id"]  # §A.1 : identifiant généré par le serveur
    assert case_id.startswith("CAS-")
    assert opened.json()["opening_reason"] == "patient inconscient"

    # 2) Le médecin approuve la demande AUTOMATIQUE du dossier : aucun agent_id ni
    #    identifiant d'autorisation n'est saisi ; TOTP frais obligatoire.
    doc = _login(client, secrets, Role.DOCTOR)
    r = client.post("/emergencies/authorizations", headers=_h(doc),
                    json={"case_id": case_id, "doctor_notes": "urgence vitale",
                          "identity_unknown": True, "care_necessary": True,
                          "code": pyotp.TOTP(secrets[Role.DOCTOR]).at(time.time(), counter_offset=1)})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    assert "authorization_id" not in r.json()  # §2 : jamais exposé à l'utilisateur

    # 3) L'agent effectue le 1:N SANS saisir de code (autorisation résolue côté serveur).
    r = client.post("/emergencies/search", headers=_h(agent),
                    data={"case_id": case_id, "degraded_reason": "Visage masqué"},
                    files={"fingerprint": ("q.png", png, "image/png")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["identity_status"] == "unconfirmed"
    assert body["mode"] == "degraded"
    assert body["candidate_id"] == patient_id
    assert body["outcome"] == "candidat_non_confirme"

    # 4) Décision 2 : accès résumé (provenance vérifiée) puis lecture minimale.
    r = client.post(f"/emergencies/{case_id}/summary-access", headers=_h(doc),
                    json={"candidate_id": patient_id, "reason": "corr. forte"})
    assert r.status_code == 200, r.text
    grant_id = r.json()["grant_id"]
    r = client.post(f"/emergencies/{case_id}/summary", headers=_h(doc),
                    data={"candidate_id": patient_id, "grant_id": grant_id})
    assert r.status_code == 200, r.text
    assert r.json()["vital_alerts"] == "allergie pénicilline"
    assert r.json()["identity_status"] == "unconfirmed"

    # 5) Audit lisible par l'auditeur, chaîne intacte.
    auditor = _login(client, secrets, Role.AUDITOR)
    r = client.get("/audit/events", headers=_h(auditor))
    assert r.status_code == 200
    actions = [e["action"] for e in r.json()["events"]]
    assert "authorization_requested" in actions  # §2 : demande auto à l'ouverture
    assert "authorization_activated" in actions  # §3 : approbation du médecin
    assert "search_performed" in actions


def test_recherche_sans_autorisation_refusee(client_ctx):
    client, secrets = client_ctx
    agent = _login(client, secrets, Role.EMERGENCY_AGENT)
    r = client.post("/emergencies/search", headers=_h(agent),
                    data={"case_id": "CASE_X", "authorization_id": "AUTH_bidon"},
                    files={"fingerprint": ("q.png", _fingerprint_png(1), "image/png")})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "SEARCH_NOT_AUTHORIZED"


def test_enrolement_sans_consentement_refuse(client_ctx):
    client, secrets = client_ctx
    enr = _login(client, secrets, Role.ENROLLMENT_AGENT)
    r = client.post("/enrollments", headers=_h(enr),
                    data={"consent": "false", "notice_version": "v1"},
                    files={"fingerprint": ("f.png", _fingerprint_png(1), "image/png")})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "INVALID_INPUT"


def test_face_sans_moteur_renvoie_503(client_ctx, monkeypatch):
    monkeypatch.setattr(BiometricExtractors, "_ensure_face_engine", _missing_engine)
    client, secrets = client_ctx
    enr = _login(client, secrets, Role.ENROLLMENT_AGENT)
    r = client.post("/enrollments", headers=_h(enr),
                    data={"patient_id": _consent(client, enr)},
                    files={"face": ("face.png", _fingerprint_png(1), "image/png")})
    assert r.status_code == 503  # moteur visage indisponible (torch absent)


def _flat_png() -> bytes:
    """Image uniforme : décodable mais rejetée par le contrôle qualité FingerCode."""
    buf = io.BytesIO()
    Image.fromarray(np.full((200, 200), 127, dtype=np.uint8), mode="L").save(buf, format="PNG")
    return buf.getvalue()


def test_capture_mauvaise_qualite_renvoie_422_pas_500(client_ctx):
    # Un rejet qualité à l'extraction doit être un 422 propre (recapture possible),
    # pas un 500 ; l'extraction précédant la consommation, l'autorisation n'est pas épuisée.
    client, secrets = client_ctx
    enr = _login(client, secrets, Role.ENROLLMENT_AGENT)
    r = client.post("/enrollments", headers=_h(enr),
                    data={"patient_id": _consent(client, enr)},
                    files={"fingerprint": ("f.png", _flat_png(), "image/png")})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "INVALID_INPUT"


def test_horodatage_non_numerique_renvoie_422(client_ctx):
    client, secrets = client_ctx
    agent = _login(client, secrets, Role.EMERGENCY_AGENT)
    headers = _h(agent)
    headers["X-Timestamp"] = "pas-un-nombre"
    r = client.post("/emergencies/search", headers=headers,
                    data={"case_id": "CASE_T", "authorization_id": "AUTH_x"},
                    files={"fingerprint": ("q.png", _fingerprint_png(1), "image/png")})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "INVALID_INPUT"


def test_autorisation_et_reprise_apres_rejet(client_ctx, monkeypatch):
    """Nouveau parcours §2–§4 : demande automatique → approbation (TOTP frais,
    attestations, anti-rejeu) → recherche SANS code (autorisation résolue côté
    serveur) ; une mauvaise capture ne consomme pas ; usage unique ensuite."""
    client, secrets = client_ctx
    agent = _login(client, secrets, Role.EMERGENCY_AGENT)
    instant = time.time()
    monkeypatch.setattr(time, "time", lambda: instant)
    doc = _login(client, secrets, Role.DOCTOR)
    totp = pyotp.TOTP(secrets[Role.DOCTOR])

    # Aucune demande tant que le cas n'est pas ouvert (le médecin ne voit rien) :
    # refus AVANT toute vérification de code (le code de connexion n'est pas brûlé).
    assert client.post("/emergencies/authorizations", headers=_h(doc),
                       json={"case_id": "CAS-inexistant", "doctor_notes": "x",
                             "identity_unknown": True, "care_necessary": True,
                             "code": totp.at(instant)}).status_code == 403
    opened = client.post("/emergencies", headers=_h(agent), json={"opening_reason": "simulation"})
    assert opened.is_success
    case_id = opened.json()["case_id"]  # identifiant généré par le serveur
    decision = {"case_id": case_id, "doctor_notes": "simulation",
                "identity_unknown": True, "care_necessary": True, "code": totp.at(instant)}

    def approve(**updates):
        return client.post("/emergencies/authorizations", headers=_h(doc), json={**decision, **updates})

    # Les deux attestations sont obligatoires (rejet AVANT toute vérification de code).
    assert approve(care_necessary=False).status_code == 422
    assert approve(identity_unknown=False).status_code == 422
    # TOTP frais obligatoire : le code de connexion (déjà consommé) est refusé.
    assert approve().status_code == 401
    code = totp.at(time.time(), counter_offset=1)
    assert approve(code=code).json()["status"] == "active"
    # Demande déjà traitée : plus rien à approuver (anti-rejeu de la demande).
    assert approve(code=code).status_code == 403
    calls = []

    def fake(self, data, mime):
        calls.append(mime)
        return np.ones(512)

    monkeypatch.setattr(BiometricExtractors, "extract_face", fake)

    def search(reason="main indisponible", png=None):
        return client.post("/emergencies/search", headers=_h(agent),
                           data={"case_id": case_id, "degraded_reason": reason},
                           files={"face": ("test.png", png or _flat_png(), "image/png")})

    # §4 : l'agent interroge le statut (débloqué = active), sans jamais voir d'identifiant.
    status = client.get(f"/emergencies/{case_id}/authorization-status", headers=_h(agent)).json()
    assert status["status"] == "active" and status["remaining_seconds"] > 0
    # Une capture inexploitable ne consomme pas l'autorisation (extraction avant consommation).
    assert search(png=b"invalid").status_code == 422
    assert calls == []
    assert search(reason="  ").status_code == 422
    result = search()
    assert result.is_success
    assert result.json()["temporary_identity_id"]
    # Usage unique : l'autorisation est consommée, plus aucune active -> refus.
    assert search().status_code == 403
    assert client.get(f"/emergencies/{case_id}/authorization-status",
                      headers=_h(agent)).json()["status"] == "consumed"
    assert len(calls) == 2


def test_choix_independants_et_retrait(client_ctx):
    client, secrets = client_ctx
    token = _login(client, secrets, Role.ENROLLMENT_AGENT)
    for missing in ("granted", "informed", "identity_checked"):
        data = {"granted": True, "identity_checked": True, "informed": True,
                "summary": False, "emergency": False, "notice_version": "v2", missing: False}
        assert client.post("/patients/consent", headers=_h(token), json=data).status_code == 422
    patient = _consent(client, token, emergency=False)
    url = f"/patients/{patient}/consent"
    choices = client.get(url, headers=_h(token)).json()
    assert not choices["emergency_identification"]
    assert choices["medical_summary"]
    assert client.post(url + "/revoke", headers=_h(token)).is_success
    assert not client.get(url, headers=_h(token)).json()["biometric_enrollment"]
    assert client.post("/enrollments", headers=_h(token), data={"patient_id": patient},
                       files={"fingerprint": ("f.png", _fingerprint_png(), "image/png")}).status_code == 422
    assert client.post("/auth/logout", headers=_h(token)).is_success
    assert client.get(url, headers=_h(token)).status_code == 401


def test_visage_rejete_lorsque_le_moteur_est_disponible(client_ctx, monkeypatch):
    face_module = pytest.importorskip("backend.app.biometrics.face")

    class Engine:
        def extract_template(self, *args):
            raise face_module.FaceError("NO_FACE", "Détail interne")

    monkeypatch.setattr(face_module, "FaceEngine", Engine)
    client, secrets = client_ctx
    token = _login(client, secrets, Role.ENROLLMENT_AGENT)
    resp = client.post("/enrollments", headers=_h(token),
                       data={"patient_id": _consent(client, token)},
                       files={"face": ("test.png", _flat_png(), "image/png")})
    assert resp.status_code == 422
    assert "Détail interne" not in resp.text


def test_controle_etablissement_des_routes_metier_et_audit(client_ctx, monkeypatch):
    from dataclasses import replace

    from backend.app.security.auth import AuthService

    client, secrets = client_ctx
    audit = _login(client, secrets, Role.AUDITOR)
    agent = _login(client, secrets, Role.EMERGENCY_AGENT)
    authenticate = AuthService.authenticate
    monkeypatch.setattr(AuthService, "authenticate",
                        lambda self, token: replace(authenticate(self, token), hospital_id="AUTRE"))
    assert client.get("/audit/events", headers=_h(audit)).status_code == 403
    assert client.post("/emergencies", headers=_h(agent),
                       json={"opening_reason": "x"}).status_code == 403


def test_fichiers_publics_limites(client_ctx):
    client, _ = client_ctx
    assert client.get("/static/tests/test_workflow.py").status_code == 404
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200
