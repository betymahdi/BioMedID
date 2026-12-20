"""UX interface (branche feat/ux-interface) — vérifie, via l'API réelle (sans
torch, empreintes SYNTHÉTIQUES), les apports du brief :

  A) identifiant de dossier généré par le serveur ; motif de l'agent + précisions
     du médecin conservés séparément (le motif de l'agent n'est jamais écrasé) ;
  B) bouton « Poursuivre sans biométrie » (ferme la recherche, audit, pas de résumé) ;
  E) retour qualité par image à l'enrôlement et en urgence (Capturé / Échec).

Aucune règle de sécurité n'est abaissée (RBAC, hôpital, séparation des rôles).
"""
from __future__ import annotations

import io
import time

import pyotp
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.api.extractors import BiometricExtractors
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
from backend.tests.app.test_api_smoke import PASSWORD, _fingerprint_png, _flat_png

_N = {"i": 0}


@pytest.fixture()
def ctx():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    services = SecurityServices.build(conn, settings)
    secrets = {r: create_staff_account(conn, settings, staff_id=f"STF_{r.value}",
                                        role=r, password=PASSWORD, hospital_id="HOP_DEMO") for r in Role}
    biohash = BioHashSettings.from_key(b"K" * 32, hospital_id="HOP_DEMO")
    sf = open_app_db(":memory:")
    enroll = EnrollmentService(sf, biohash, services.crypto, services.audit)
    emergency = EmergencyService(services, biohash, enroll, sf)
    client = TestClient(create_app(AppContext(services, biohash, enroll, emergency, BiometricExtractors())))
    return {"client": client, "secrets": secrets, "services": services}


def _h(token: str) -> dict:
    _N["i"] += 1
    return {"Authorization": f"Bearer {token}", "X-Request-Id": f"u{_N['i']}-{time.time()}",
            "X-Timestamp": str(time.time())}


def _login(ctx, role: Role) -> str:
    client = ctx["client"]
    p = client.post("/auth/login", json={"staff_id": f"STF_{role.value}", "password": PASSWORD}).json()["partial_token"]
    code = pyotp.TOTP(ctx["secrets"][role]).now()
    return client.post("/auth/mfa/verify", headers={"Authorization": f"Bearer {p}"}, json={"code": code}).json()["token"]


def _open(ctx, agent, reason="patient inconscient") -> str:
    r = ctx["client"].post("/emergencies", headers=_h(agent), json={"opening_reason": reason})
    assert r.status_code == 200, r.text
    return r.json()["case_id"]


def _approve(ctx, doc, case_id, *, notes="") -> None:
    code = pyotp.TOTP(ctx["secrets"][Role.DOCTOR]).at(time.time(), counter_offset=1)
    r = ctx["client"].post("/emergencies/authorizations", headers=_h(doc),
                           json={"case_id": case_id, "doctor_notes": notes,
                                 "identity_unknown": True, "care_necessary": True, "code": code})
    assert r.status_code == 200, r.text


# --- A : identifiant généré par le serveur --------------------------------
def test_identifiant_genere_par_le_serveur(ctx):
    agent = _login(ctx, Role.EMERGENCY_AGENT)
    first = _open(ctx, agent)
    second = _open(ctx, agent)
    assert first.startswith("CAS-") and second.startswith("CAS-")
    assert first != second  # généré à chaque ouverture, jamais fourni par le client


def test_motif_d_ouverture_obligatoire(ctx):
    agent = _login(ctx, Role.EMERGENCY_AGENT)
    # Pas de motif -> refus de validation (texte court obligatoire).
    assert ctx["client"].post("/emergencies", headers=_h(agent), json={}).status_code == 422
    assert ctx["client"].post("/emergencies", headers=_h(agent),
                              json={"opening_reason": "   "}).status_code == 422


# --- A : motif agent conservé, précisions médecin séparées ----------------
def test_motif_agent_et_precisions_medecin_conserves(ctx):
    agent = _login(ctx, Role.EMERGENCY_AGENT)
    doc = _login(ctx, Role.DOCTOR)
    case_id = _open(ctx, agent, reason="motif agent")
    # Le médecin voit le motif de l'agent dans « À autoriser ».
    inbox = ctx["client"].get("/emergencies/authorizations/pending", headers=_h(doc)).json()["requests"]
    assert any(r["case_id"] == case_id and r["opening_reason"] == "motif agent" for r in inbox)
    _approve(ctx, doc, case_id, notes="précisions médecin")
    # Motif de l'agent JAMAIS écrasé (toujours sur le dossier).
    case = ctx["client"].get(f"/emergencies/{case_id}", headers=_h(agent)).json()
    assert case["opening_reason"] == "motif agent"
    # Précisions du médecin conservées à part (justification de l'autorisation).
    row = ctx["services"].conn.execute(
        "SELECT medical_reason FROM search_authorizations WHERE case_id=?", (case_id,)).fetchone()
    assert row["medical_reason"] == "précisions médecin"


def test_sans_precisions_repli_sur_le_motif_de_l_agent(ctx):
    agent = _login(ctx, Role.EMERGENCY_AGENT)
    doc = _login(ctx, Role.DOCTOR)
    case_id = _open(ctx, agent, reason="motif agent seul")
    _approve(ctx, doc, case_id, notes="")  # pas de précisions
    case = ctx["client"].get(f"/emergencies/{case_id}", headers=_h(agent)).json()
    assert case["opening_reason"] == "motif agent seul"
    row = ctx["services"].conn.execute(
        "SELECT medical_reason FROM search_authorizations WHERE case_id=?", (case_id,)).fetchone()
    assert row["medical_reason"] == "motif agent seul"  # repli, le dossier garde son motif


# --- B : poursuivre sans biométrie ----------------------------------------
def test_poursuivre_sans_biometrie(ctx):
    agent = _login(ctx, Role.EMERGENCY_AGENT)
    doc = _login(ctx, Role.DOCTOR)
    case_id = _open(ctx, agent)
    _approve(ctx, doc, case_id)
    # Un agent ne peut pas prendre cette décision médicale.
    assert ctx["client"].post(f"/emergencies/{case_id}/continue-without-biometrics",
                              headers=_h(agent)).status_code == 403
    r = ctx["client"].post(f"/emergencies/{case_id}/continue-without-biometrics", headers=_h(doc))
    assert r.status_code == 200 and r.json()["status"] == "closed"
    # La recherche biométrique est fermée : plus de capture possible.
    assert ctx["client"].get(f"/emergencies/{case_id}", headers=_h(agent)).json()["status"] == "closed"
    search = ctx["client"].post("/emergencies/search", headers=_h(agent),
                                data={"case_id": case_id, "degraded_reason": "x"},
                                files={"fingerprint": ("q.png", _fingerprint_png(), "image/png")})
    assert search.status_code in (403, 404, 409)  # dossier fermé : aucune recherche
    # L'audit consigne la décision, sans donnée biométrique.
    auditor = _login(ctx, Role.AUDITOR)
    actions = [e["action"] for e in ctx["client"].get("/audit/events", headers=_h(auditor)).json()["events"]]
    assert "care_without_biometrics" in actions


# --- E : retour qualité par image -----------------------------------------
def test_capture_check_succes_et_echec(ctx):
    agent = _login(ctx, Role.ENROLLMENT_AGENT)

    def check(png, modality="fingerprint"):
        return ctx["client"].post("/captures/check", headers=_h(agent),
                                  data={"modality": modality},
                                  files={"file": ("f.png", png, "image/png")})

    ok = check(_fingerprint_png())
    assert ok.status_code == 200 and ok.json()["status"] == "ok"
    bad = check(_flat_png())
    assert bad.status_code == 200 and bad.json()["status"] == "fail" and bad.json()["reason"]
    invalid = check(b"pas une image")
    assert invalid.status_code == 200 and invalid.json()["status"] == "fail"
    # Aucune donnée interne renvoyée (ni image, ni biohash, ni score).
    assert set(ok.json()) == {"status", "reason"}


def test_capture_check_reserve_aux_agents(ctx):
    doc = _login(ctx, Role.DOCTOR)
    r = ctx["client"].post("/captures/check", headers=_h(doc), data={"modality": "fingerprint"},
                           files={"file": ("f.png", _fingerprint_png(), "image/png")})
    assert r.status_code == 403  # un médecin ne contrôle pas les captures


# --- Bug 2 : enrôlement ne doit pas afficher « Échec » quand il réussit --------
# Le contrôle de capture (/captures/check) et l'enrôlement (/enrollments) doivent
# suivre la MÊME validation : jamais l'un qui rejette pendant que l'autre accepte.
def _consent(ctx, agent) -> str:
    r = ctx["client"].post("/patients/consent", headers=_h(agent),
                           json={"granted": True, "informed": True, "identity_checked": True,
                                 "notice_version": "v2", "emergency": True, "summary": True})
    assert r.status_code == 200, r.text
    return r.json()["patient_id"]


def _fingerprint_tiff() -> bytes:
    """Empreinte réaliste (qui passe le contrôle qualité) ré-encodée en TIFF réduit,
    comme les images FVC2002. Ré-encodage sans perte depuis l'empreinte de test."""
    img = Image.open(io.BytesIO(_fingerprint_png()))
    img.thumbnail((256, 256))
    buf = io.BytesIO()
    img.save(buf, "TIFF")
    return buf.getvalue()


def test_check_et_enrolement_coherents_sur_image_valide(ctx):
    agent = _login(ctx, Role.ENROLLMENT_AGENT)
    pid = _consent(ctx, agent)
    tiff = _fingerprint_tiff()
    # Contrôle de capture : Capturé (succès).
    chk = ctx["client"].post("/captures/check", headers=_h(agent), data={"modality": "fingerprint"},
                             files={"file": ("f.tif", tiff, "image/tiff")})
    assert chk.status_code == 200 and chk.json()["status"] == "ok", chk.text
    # Enrôlement de la MÊME image : réussit (pas d'« Échec » résiduel possible).
    enr = ctx["client"].post("/enrollments", headers=_h(agent), data={"patient_id": pid},
                             files={"fingerprint": ("f.tif", tiff, "image/tiff")})
    assert enr.status_code == 200, enr.text
    assert enr.json()["modalities"] == ["fingerprint"]


def test_check_et_enrolement_coherents_sur_rejet(ctx):
    # Un libellé MIME non autorisé est refusé des DEUX côtés, jamais l'un sans l'autre.
    agent = _login(ctx, Role.ENROLLMENT_AGENT)
    pid = _consent(ctx, agent)
    tiff = _fingerprint_tiff()
    chk = ctx["client"].post("/captures/check", headers=_h(agent), data={"modality": "fingerprint"},
                             files={"file": ("f.tif", tiff, "application/octet-stream")})
    enr = ctx["client"].post("/enrollments", headers=_h(agent), data={"patient_id": pid},
                             files={"fingerprint": ("f.tif", tiff, "application/octet-stream")})
    assert chk.json()["status"] == "fail"
    assert enr.status_code == 422  # cohérent : les deux refusent


def test_enrolement_echoue_avec_message_exploitable(ctx):
    # Qualité insuffisante : 422 avec un message lisible (le frontend l'affiche,
    # il ne tombe pas sur « Opération refusée »).
    agent = _login(ctx, Role.ENROLLMENT_AGENT)
    pid = _consent(ctx, agent)
    enr = ctx["client"].post("/enrollments", headers=_h(agent), data={"patient_id": pid},
                             files={"fingerprint": ("f.png", _flat_png(), "image/png")})
    assert enr.status_code == 422
    assert enr.json()["error"]["message"]  # message présent et non vide
    chk = ctx["client"].post("/captures/check", headers=_h(agent), data={"modality": "fingerprint"},
                             files={"file": ("f.png", _flat_png(), "image/png")})
    assert chk.json()["status"] == "fail" and chk.json()["reason"]
