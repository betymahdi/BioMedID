"""Application FastAPI BioMed-ID (E4) — câble la sécurité E2, BioHash, enrôlement
et parcours d'urgence, plus un frontend minimal (une page par rôle).

Fabrique ``create_app(ctx)`` : les composants sont **injectés**, donc l'API est
testable sans ``torch`` ni secrets réels. ``build_app_context_from_env`` lit la
configuration (secrets hors Git) pour un lancement réel (``uvicorn``).

Toutes les routes métier passent par les contrôles E2 : authentification + MFA,
RBAC, anti-rejeu, autorisation médicale préalable. Aucune biométrie n'est
renvoyée au frontend ; une proposition reste **non confirmée**.
"""
# NB : pas de `from __future__ import annotations` — FastAPI doit lire les
# `Annotated[..., Depends(...)]` comme objets réels, pas comme chaînes.
import io
import pathlib
import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image
from pydantic import BaseModel, Field, StringConstraints

from backend.app.api.extractors import BiometricExtractors
from backend.app.api.uploads import FILE_LIMIT, CaptureRoute
from backend.app.biohash.config import BioHashSettings
from backend.app.biohash.core import BioHashError
from backend.app.biometrics.fingerprint import FingerprintError
from backend.app.db.base import open_app_db
from backend.app.emergency.service import EmergencyService
from backend.app.enrollment.service import ConsentInput, EnrollmentService, SummaryInput
from backend.app.security.access import SecurityServices
from backend.app.security.audit import AuditAction
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.deps import SecurityDeps, install_exception_handlers
from backend.app.security.errors import InputValidationError
from backend.app.security.models import Actor
from backend.app.security.rbac import Permission, Role
from backend.app.security.router import build_security_router

_FRONTEND_DIR = pathlib.Path(__file__).resolve().parents[3] / "frontend"


@dataclass
class AppContext:
    services: SecurityServices
    biohash: BioHashSettings
    enrollment: EnrollmentService
    emergency: EmergencyService
    extractors: BiometricExtractors


def build_app_context_from_env(hospital_id: str = "HOP_DEMO") -> AppContext:
    settings = SecuritySettings.from_env()
    sec_conn = open_security_db(settings.db_path)
    services = SecurityServices.build(sec_conn, settings)
    biohash = BioHashSettings.from_env(hospital_id=hospital_id)
    sf = open_app_db()
    enrollment = EnrollmentService(sf, biohash, services.crypto, services.audit)
    emergency = EmergencyService(services, biohash, enrollment, sf)
    return AppContext(services, biohash, enrollment, emergency, BiometricExtractors())


class ConsentRequest(BaseModel):
    granted: Literal[True]
    informed: Literal[True]
    identity_checked: Literal[True]
    emergency: bool
    summary: bool
    notice_version: Literal["v2"]


class OpenRequest(BaseModel):
    # §A.1 : l'identifiant du dossier est **généré par le serveur**, jamais fourni
    # par le client. §A.2 : motif d'ouverture (texte court) obligatoire et non vide.
    opening_reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    # §1 : heure d'arrivée aux urgences (epoch secondes). Défaut serveur =
    # maintenant ; jamais dans le futur (validé dans le service).
    arrived_at: float | None = Field(default=None, ge=0)


class FollowupRequest(BaseModel):
    informed: Literal[True]
    opposed: bool


# Borne anti-bombe de décompression, PARTAGÉE par l'enrôlement et le contrôle.
_MAX_PIXELS = 16_000_000


def _bounded_image(data: bytes) -> None:
    """Bornes communes à l'enrôlement et au contrôle de capture : taille du fichier
    et dimensions (anti-bombe). Le format réel (et le type MIME autorisé) est validé
    par l'extracteur — source unique de vérité — et non par un libellé de navigateur,
    qui varie (image/jpeg vs image/pjpeg, image/tiff vs image/tif…) et rejetait à tort
    des images valides. L'enrôlement et le contrôle suivent ainsi la MÊME logique."""
    if not data or len(data) > FILE_LIMIT:
        raise InputValidationError("Capture vide ou supérieure à 10 Mo")
    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > _MAX_PIXELS:
            raise InputValidationError("Image trop grande (dimensions)")


def _captures_from_uploads(ctx: AppContext, face: UploadFile | None,
                           fingerprint: UploadFile | None) -> dict:
    captures = {}
    for name, upload, extract in (("face", face, ctx.extractors.extract_face),
                                  ("fingerprint", fingerprint, ctx.extractors.extract_fingerprint)):
        if not upload:
            continue
        try:
            data = upload.file.read(FILE_LIMIT + 1)
            _bounded_image(data)
            captures[name] = extract(data, upload.content_type)
        except (FingerprintError, BioHashError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise InputValidationError("Capture inexploitable. Vérifiez le format et la qualité.") from exc
        finally:
            upload.file.close()
    return captures


# §E : raisons courtes et SÛRES du contrôle qualité (jamais de détail interne,
# ni image, ni BioHash, ni score). Mappées depuis les codes d'erreur E3.
_CAPTURE_REASONS = {
    "NO_FACE": "Aucun visage détecté",
    "MULTIPLE_FACES": "Plusieurs visages détectés",
    "LOW_FACE_QUALITY": "Visage flou ou mal éclairé",
    "LOW_FINGERPRINT_QUALITY": "Empreinte trop faible ou floue",
    "INVALID_IMAGE": "Image invalide (format ou résolution)",
}


def _check_one_capture(ctx: AppContext, modality: str, upload: UploadFile) -> tuple[bool, str]:
    """Valide UNE capture et renvoie (succès, raison courte). Ne renvoie jamais
    l'image, le BioHash ni un score ; seulement un verdict lisible."""
    try:
        data = upload.file.read(FILE_LIMIT + 1)
        _bounded_image(data)  # MÊME validation que l'enrôlement
        extract = ctx.extractors.extract_face if modality == "face" else ctx.extractors.extract_fingerprint
        extract(data, upload.content_type)
    except FingerprintError as exc:
        return False, _CAPTURE_REASONS.get(exc.code, "Empreinte inexploitable")
    except InputValidationError as exc:
        reason = _CAPTURE_REASONS.get(getattr(exc, "reason_code", ""))
        return False, reason or exc.message or "Capture invalide"
    except (BioHashError, OSError, ValueError, Image.DecompressionBombError):
        return False, "Image illisible ou format invalide"
    finally:
        upload.file.close()
    return True, "Capturé"


def _parse_timestamp(raw: str) -> float:
    """Convertit l'en-tête ``X-Timestamp`` en float ; en-tête non numérique ->
    ``InputValidationError`` (422) plutôt qu'un 500 non maîtrisé."""
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise InputValidationError("En-tête X-Timestamp invalide") from exc


def create_app(ctx: AppContext) -> FastAPI:
    app = FastAPI(title="BioMed-ID", version="usecase-1hopital")
    install_exception_handlers(app)
    deps = SecurityDeps(ctx.services, ctx.biohash.hospital_id)
    uploads = APIRouter(route_class=CaptureRoute)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Ne pas renvoyer le contenu d’un champ rejeté (MFA, justification, etc.).
        error = InputValidationError("Vérifiez les champs obligatoires et leur format.")
        return JSONResponse(status_code=422, content=error.to_response())

    @app.middleware("http")
    async def privacy(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
            )
        return response

    # Routes de sécurité E2 (auth, autorisation, résumé-accès, audit, staff).
    app.include_router(build_security_router(ctx.services, ctx.emergency, hospital_id=ctx.biohash.hospital_id))

    EnrollAgent = Annotated[Actor, Depends(deps.require_permission(Permission.ENROLL))]
    SearchAgent = Annotated[Actor, Depends(deps.require_permission(Permission.SEARCH_1N))]
    CaseReader = Annotated[Actor, Depends(deps.require_roles(Role.EMERGENCY_AGENT, Role.DOCTOR))]
    CaptureChecker = Annotated[Actor, Depends(deps.require_roles(Role.ENROLLMENT_AGENT, Role.EMERGENCY_AGENT))]
    Doctor = Annotated[Actor, Depends(deps.require_permission(Permission.ACCESS_MEDICAL_SUMMARY))]
    Admin = Annotated[Actor, Depends(deps.require_permission(Permission.MANAGE_REFERENCES_ADMIN))]
    AntiReplay = Annotated[None, Depends(deps.anti_replay())]

    @app.get("/health")
    def health() -> dict:
        face_ok = True
        try:
            ctx.extractors._ensure_face_engine()
        except Exception:  # noqa: BLE001
            face_ok = False
        return {"status": "ok", "hospital_id": ctx.biohash.hospital_id, "face_engine": face_ok}

    # --- Enrôlement (agent d'enrôlement) ---
    @app.post("/patients/consent")
    def register_consent(body: ConsentRequest, actor: EnrollAgent, _n: AntiReplay) -> dict:
        patient_id = ctx.enrollment.register_consent(actor, ConsentInput(**body.model_dump()))
        return {"patient_id": patient_id, "status": "pending"}

    @uploads.post("/enrollments")
    def enroll(actor: EnrollAgent, _n: AntiReplay, patient_id: Annotated[str, Form()] = "",
               allergies: Annotated[str, Form(max_length=200)] = "",
               treatments: Annotated[str, Form(max_length=200)] = "",
               vital_alerts: Annotated[str, Form(max_length=200)] = "",
               blood_group: Annotated[Literal["", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"], Form()] = "",
               face: UploadFile | None = None, fingerprint: UploadFile | None = None) -> dict:
        ctx.enrollment.check_pending(actor, patient_id)
        captures = _captures_from_uploads(ctx, face, fingerprint)
        result = ctx.enrollment.enroll_patient(
            actor, captures=captures, patient_id=patient_id,
            medical_summary=SummaryInput(allergies=allergies, treatments=treatments,
                                         vital_alerts=vital_alerts, blood_group=blood_group),
        )
        return {"patient_id": result.patient_id, "modalities": result.modalities}

    @uploads.post("/captures/check")
    def capture_check(actor: CaptureChecker,
                      modality: Annotated[Literal["face", "fingerprint"], Form()],
                      file: UploadFile) -> dict:
        # §E : retour immédiat succès/échec par image (sans image, BioHash ni score).
        ok, reason = _check_one_capture(ctx, modality, file)
        return {"status": "ok" if ok else "fail", "reason": reason}

    @app.get("/patients/{patient_id}/consent")
    def consent_choices(patient_id: str, actor: EnrollAgent) -> dict:
        return ctx.enrollment.consent_choices(actor, patient_id)

    @app.post("/patients/{patient_id}/consent/revoke")
    def revoke_consent(patient_id: str, actor: EnrollAgent, _n: AntiReplay) -> dict:
        ctx.enrollment.revoke_consent(actor, patient_id)
        return {"patient_id": patient_id, "status": "revoked"}

    # --- Cycle de vie des références (administrateur) ---
    @app.post("/patients/{patient_id}/references/{action}")
    def reference_lifecycle(patient_id: str, action: str, actor: Admin, _n: AntiReplay) -> dict:
        ops = {"suspend": ctx.enrollment.suspend_reference,
               "reactivate": ctx.enrollment.reactivate_reference,
               "revoke": ctx.enrollment.revoke_reference}
        if action not in ops:
            raise InputValidationError("Action de cycle de vie inconnue")
        ops[action](actor, patient_id)
        return {"patient_id": patient_id, "action": action}

    # --- Recherche 1:N d'urgence (agent des urgences) ---
    @app.post("/emergencies")
    def open_case(body: OpenRequest, actor: SearchAgent, _n: AntiReplay) -> dict:
        # L'identifiant est généré côté serveur (l'agent ne le saisit jamais).
        case_id = "CAS-" + uuid.uuid4().hex[:16]
        ctx.emergency.open_case(actor, case_id, opening_reason=body.opening_reason,
                                arrived_at=body.arrived_at)
        case = ctx.emergency.get_case(actor, case_id)
        return {"case_id": case_id, "opened_by": actor.staff_id, "status": "open",
                "arrived_at": case.arrived_at, "opening_reason": case.opening_reason}

    @app.get("/emergencies/{case_id}/authorization-status")
    def authorization_status(case_id: str, actor: SearchAgent) -> dict:
        # §4 : l'agent sonde ce statut toutes les 3 s. Aucun identifiant exposé ;
        # la capture se débloque quand status == "active" (temps restant fourni).
        return ctx.emergency.authorization_status(actor, case_id)

    @uploads.post("/emergencies/search")
    def emergency_search(request: Request, actor: SearchAgent,
                         case_id: Annotated[str, Form(max_length=64)],
                         degraded_reason: Annotated[str, Form(max_length=200)] = "",
                         face: UploadFile | None = None, fingerprint: UploadFile | None = None) -> dict:
        # §4 : l'agent ne saisit PLUS d'autorisation ; le serveur la résout.
        def extract():
            try:
                return _captures_from_uploads(ctx, face, fingerprint)
            except InputValidationError:
                ctx.services.audit.record(AuditAction.QUALITY_REJECTED, actor=actor.staff_id,
                                          role=actor.role, case_id=case_id, outcome="retry")
                raise

        result = ctx.emergency.run_search_for_agent(
            actor, case_id=case_id, query_captures=extract,
            degraded_reason=degraded_reason, nonce=request.headers.get("X-Request-Id", ""),
            timestamp=_parse_timestamp(request.headers.get("X-Timestamp", "")),
        )
        return {
            "case_id": result.case_id, "decision": result.decision, "outcome": result.outcome,
            "identity_status": result.identity_status, "candidate_id": result.candidate_id,
            "mode": result.mode, "used_modalities": result.used_modalities,
            "reason_code": result.reason_code, "score": result.score,
            "temporary_identity_id": result.temporary_identity_id, "quality_notes": result.quality_notes,
        }

    app.include_router(uploads)

    @app.get("/emergencies/{case_id}")
    def emergency_case(case_id: str, actor: CaseReader) -> dict:
        case = ctx.emergency.get_case(actor, case_id)
        return {"case_id": case.case_id, "status": case.status, "outcome": case.outcome,
                "opened_by": case.opened_by, "informed": case.informed_at is not None,
                "candidate_id": case.candidate_id, "temporary_identity_id": case.temporary_identity_id,
                "identity_status": "unconfirmed", "degraded": bool(case.degraded_reason),
                "arrived_at": case.arrived_at, "opening_reason": case.opening_reason}

    @app.post("/emergencies/{case_id}/followup")
    def followup(case_id: str, body: FollowupRequest, actor: Doctor, _n: AntiReplay) -> dict:
        ctx.emergency.record_followup(actor, case_id, opposed=body.opposed)
        return {"case_id": case_id, "informed": True, "opposed": body.opposed}

    # --- Résumé médical minimal (médecin, après 2e décision) ---
    @app.post("/emergencies/{case_id}/summary")
    def read_summary(case_id: str, actor: Doctor, _n: AntiReplay,
                     candidate_id: Annotated[str, Form()],
                     grant_id: Annotated[str, Form()]) -> dict:
        return ctx.emergency.read_summary(actor, case_id, candidate_id, grant_id)

    @app.post("/emergencies/{case_id}/continue-without-biometrics")
    def continue_without_biometrics(case_id: str, actor: Doctor, _n: AntiReplay) -> dict:
        # §B.2 : ferme la recherche biométrique ; les soins continuent sans identification.
        ctx.emergency.continue_without_biometrics(actor, case_id)
        return {"case_id": case_id, "status": "closed"}

    # --- Frontend minimal (une page par rôle) ---
    if _FRONTEND_DIR.exists():
        @app.get("/static/app.js", include_in_schema=False)
        def app_script() -> FileResponse:
            return FileResponse(_FRONTEND_DIR / "app.js", media_type="text/javascript")

        @app.get("/static/style.css", include_in_schema=False)
        def stylesheet() -> FileResponse:
            return FileResponse(_FRONTEND_DIR / "style.css", media_type="text/css")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(str(_FRONTEND_DIR / "index.html"))

    return app


def build_default_app() -> FastAPI:
    """Point d'entrée uvicorn : ``uvicorn backend.app.api.main:build_default_app --factory``."""
    return create_app(build_app_context_from_env())


__all__ = ["AppContext", "build_app_context_from_env", "build_default_app", "create_app"]
