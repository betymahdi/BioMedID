"""Routes minimales de la couche sécurité — à intégrer par E4.

Ces routes s'appuient uniquement sur les services et dépendances E2. Elles ne
contiennent aucune logique métier d'E4 (ni ``/emergencies/search``, qui reste à
E4 et appelle la brique :func:`backend.app.security.access.run_authorized_search`).

Routes :
    POST  /auth/login                         (étape 1 : mot de passe)
    POST  /auth/mfa/verify                     (étape 2 : TOTP)
    POST  /emergencies/authorizations          (médecin : décision 1)
    POST  /emergencies/{case_id}/summary-access (médecin : décision 2)
    GET   /audit/events                        (auditeur)
    PATCH /staff/{staff_id}/status             (administrateur)
"""
# NB : pas de `from __future__ import annotations` ici — FastAPI doit lire les
# annotations `Annotated[..., Depends(...)]` comme objets réels (dépendances en
# portée locale), pas comme chaînes.
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.app.security.access import SecurityServices
from backend.app.security.deps import SecurityDeps, _bearer_token, client_ip
from backend.app.security.models import Actor
from backend.app.security.rbac import Permission


class LoginRequest(BaseModel):
    staff_id: str = Field(min_length=1)
    password: str = Field(min_length=1)


class MfaVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class AuthorizationRequest(BaseModel):
    case_id: str = Field(min_length=1)
    medical_reason: str = Field(min_length=1)


class SummaryAccessRequest(BaseModel):
    candidate_id: str = Field(min_length=1)
    decision: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class StaffStatusRequest(BaseModel):
    status: str = Field(min_length=1)


def build_security_router(services: SecurityServices) -> APIRouter:
    deps = SecurityDeps(services)
    router = APIRouter()

    @router.post("/auth/login")
    def login(body: LoginRequest, request: Request) -> dict:
        partial = services.auth.start_login(body.staff_id, body.password, ip=client_ip(request))
        return {"partial_token": partial, "mfa_required": True}

    @router.post("/auth/mfa/verify")
    def mfa_verify(body: MfaVerifyRequest, request: Request) -> dict:
        token = services.auth.complete_login(_bearer_token(request), body.code, ip=client_ip(request))
        return {"token": token}

    DoctorAuthorize = Annotated[Actor, Depends(deps.require_permission(Permission.AUTHORIZE_SEARCH))]
    DoctorSummary = Annotated[Actor, Depends(deps.require_permission(Permission.ACCESS_MEDICAL_SUMMARY))]
    Auditor = Annotated[Actor, Depends(deps.require_permission(Permission.READ_AUDIT))]
    Admin = Annotated[Actor, Depends(deps.require_permission(Permission.MANAGE_ACCOUNTS))]
    AntiReplay = Annotated[None, Depends(deps.anti_replay())]

    @router.post("/emergencies/authorizations")
    def create_authorization(body: AuthorizationRequest, actor: DoctorAuthorize, _nonce: AntiReplay) -> dict:
        authorization_id = services.authz.create_search_authorization(actor, body.case_id, body.medical_reason)
        return {"authorization_id": authorization_id}

    @router.post("/emergencies/{case_id}/summary-access")
    def summary_access(case_id: str, body: SummaryAccessRequest, actor: DoctorSummary, _nonce: AntiReplay) -> dict:
        grant_id = services.authz.request_summary_access(
            actor, case_id, body.candidate_id, decision=body.decision, reason=body.reason
        )
        return {"grant_id": grant_id, "identity_status": "unconfirmed"}

    @router.get("/audit/events")
    def audit_events(actor: Auditor) -> dict:
        return {"events": services.audit.read_events(actor.role)}

    @router.patch("/staff/{staff_id}/status")
    def staff_status(staff_id: str, body: StaffStatusRequest, actor: Admin) -> dict:
        services.auth.set_account_status(actor, staff_id, body.status)
        return {"staff_id": staff_id, "status": body.status}

    return router
