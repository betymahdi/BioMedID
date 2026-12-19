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
from typing import Annotated, Literal, Protocol

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.app.security.access import SecurityServices
from backend.app.security.deps import SecurityDeps, _bearer_token, client_ip
from backend.app.security.errors import InputValidationError, SearchNotAuthorizedError
from backend.app.security.models import Actor
from backend.app.security.rbac import Permission


class LoginRequest(BaseModel):
    staff_id: str = Field(min_length=1)
    password: str = Field(min_length=1)


class MfaVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class AuthorizationApproveRequest(BaseModel):
    # §2–§3 : le médecin approuve la demande AUTOMATIQUE du dossier. Aucun agent_id
    # ni aucun identifiant d'autorisation n'est saisi : ils sont liés côté serveur.
    # `doctor_notes` = précisions FACULTATIVES ; elles n'écrasent pas le motif de
    # l'agent (conservé sur le dossier).
    case_id: str = Field(min_length=1, max_length=64)
    doctor_notes: str = Field(default="", max_length=500)
    identity_unknown: Literal[True]
    care_necessary: Literal[True]
    code: str = Field(pattern=r"^[0-9]{6}$")


class AuthorizationRefuseRequest(BaseModel):
    case_id: str = Field(min_length=1, max_length=64)


class SummaryAccessRequest(BaseModel):
    # §3.d : le client ne fournit PAS la décision ; elle est dérivée côté serveur
    # du résultat de recherche enregistré pour ce dossier.
    candidate_id: str = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=500)


class StaffStatusRequest(BaseModel):
    status: str = Field(min_length=1)


class CasePolicy(Protocol):
    def check_assignment(self, doctor: Actor, case_id: str, agent_id: str) -> None: ...
    def require_summary(self, doctor: Actor, case_id: str, candidate_id: str) -> None: ...
    def authorization_inbox(self, doctor: Actor) -> list[dict]: ...
    def approve_authorization(self, doctor: Actor, case_id: str, *, doctor_notes: str = "") -> str: ...


def build_security_router(services: SecurityServices, cases: CasePolicy, *,
                          hospital_id: str | None = None) -> APIRouter:
    deps = SecurityDeps(services, hospital_id)
    router = APIRouter()

    @router.post("/auth/login")
    def login(body: LoginRequest, request: Request) -> dict:
        partial = services.auth.start_login(body.staff_id, body.password, ip=client_ip(request))
        return {"partial_token": partial, "mfa_required": True}

    @router.post("/auth/mfa/verify")
    def mfa_verify(body: MfaVerifyRequest, request: Request) -> dict:
        token = services.auth.complete_login(_bearer_token(request), body.code, ip=client_ip(request))
        actor = services.auth.authenticate(token)
        return {"token": token, "role": actor.role.value, "staff_id": actor.staff_id}

    AntiReplay = Annotated[None, Depends(deps.anti_replay())]

    @router.post("/auth/logout")
    def logout(request: Request, actor: Annotated[Actor, Depends(deps.require_mfa())], _nonce: AntiReplay) -> dict:
        services.auth.revoke(_bearer_token(request))
        return {"status": "disconnected"}

    DoctorAuthorize = Annotated[Actor, Depends(deps.require_permission(Permission.AUTHORIZE_SEARCH))]
    DoctorSummary = Annotated[Actor, Depends(deps.require_permission(Permission.ACCESS_MEDICAL_SUMMARY))]
    Auditor = Annotated[Actor, Depends(deps.require_permission(Permission.READ_AUDIT))]
    Admin = Annotated[Actor, Depends(deps.require_permission(Permission.MANAGE_ACCOUNTS))]

    @router.get("/emergencies/authorizations/pending")
    def pending_authorizations(actor: DoctorAuthorize) -> dict:
        # §3 : boîte « À autoriser » — demandes pending de l'hôpital du médecin.
        # Sondée toutes les 3 s par le frontend ; pas d'anti-rejeu (lecture seule).
        return {"requests": cases.authorization_inbox(actor)}

    @router.post("/emergencies/authorizations")
    def approve_authorization(body: AuthorizationApproveRequest, actor: DoctorAuthorize,
                              request: Request, _nonce: AntiReplay) -> dict:
        # §3 : approbation de la demande du dossier → autorisation ACTIVE. L'agent,
        # l'hôpital et la finalité sont liés côté serveur ; TOTP frais obligatoire.
        # On vérifie d'abord qu'une demande existe (ne pas brûler le code sinon).
        if body.case_id not in {r["case_id"] for r in cases.authorization_inbox(actor)}:
            raise SearchNotAuthorizedError("Aucune demande à approuver pour ce dossier")
        services.auth.verify_fresh_code(actor.staff_id, body.code, ip=client_ip(request))
        cases.approve_authorization(actor, body.case_id, doctor_notes=body.doctor_notes)
        return {"case_id": body.case_id, "status": "active"}

    @router.post("/emergencies/authorizations/refuse")
    def refuse_authorization(body: AuthorizationRefuseRequest, actor: DoctorAuthorize,
                             _nonce: AntiReplay) -> dict:
        # §3 : refus de la demande du dossier (aucune capture ne sera débloquée).
        services.authz.refuse_authorization_request(actor, body.case_id)
        return {"case_id": body.case_id, "status": "refused"}

    @router.post("/emergencies/{case_id}/summary-access")
    def summary_access(case_id: str, body: SummaryAccessRequest, actor: DoctorSummary, _nonce: AntiReplay) -> dict:
        cases.require_summary(actor, case_id, body.candidate_id)
        grant_id = services.authz.request_summary_access(
            actor, case_id, body.candidate_id, reason=body.reason
        )
        return {"grant_id": grant_id, "identity_status": "unconfirmed"}

    @router.get("/audit/events")
    def audit_events(actor: Auditor) -> dict:
        events = services.audit.read_events(actor.role)
        for event in events:
            event.pop("authorization_id", None)
        return {"events": events, "integrity": services.audit.verify_audit_chain()}

    @router.patch("/staff/{staff_id}/status")
    def staff_status(staff_id: str, body: StaffStatusRequest, actor: Admin) -> dict:
        if staff_id == actor.staff_id or not services.conn.execute(
            "SELECT 1 FROM staff WHERE staff_id=? AND hospital_id=?", (staff_id, actor.hospital_id)
        ).fetchone():
            raise InputValidationError("Compte non modifiable")
        services.auth.set_account_status(actor, staff_id, body.status)
        return {"staff_id": staff_id, "status": body.status}

    return router
