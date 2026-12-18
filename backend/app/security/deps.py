"""Dépendances FastAPI de la couche sécurité — à brancher par E4.

Fournit, à partir d'un :class:`SecurityServices`, des dépendances réutilisables :
acteur authentifié (jeton Bearer), exigence de MFA, contrôle RBAC par rôle ou
par permission (403 + audit), et anti-rejeu par en-têtes ``X-Request-Id`` /
``X-Timestamp``. ``install_exception_handlers`` convertit toute
:class:`SecurityError` en réponse ``{schema_version, error}`` sans fuite.

Contrôle côté serveur systématique : chaque route protégée compose
``current_actor`` + (``require_mfa`` et/ou ``require_permission``) + ``anti_replay``.
"""
from __future__ import annotations

from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.app.security.access import SecurityServices
from backend.app.security.audit import AuditAction
from backend.app.security.errors import (
    AuthenticationError,
    AuthorizationError,
    InputValidationError,
    SecurityError,
)
from backend.app.security.models import Actor
from backend.app.security.rbac import Permission, Role, require_permission


def _bearer_token(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise AuthenticationError("Jeton d'authentification manquant")
    return header[len("Bearer ") :].strip()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class SecurityDeps:
    """Fabriques de dépendances FastAPI liées à un ensemble de services."""

    def __init__(self, services: SecurityServices, hospital_id: str | None = None):
        self.services = services
        self.hospital_id = hospital_id

    def current_actor(self) -> Callable[..., Actor]:
        def dep(request: Request) -> Actor:
            actor = self.services.auth.authenticate(_bearer_token(request))
            if self.hospital_id is not None and actor.hospital_id != self.hospital_id:
                self.services.audit.record(AuditAction.ACCESS_DENIED, actor=actor.staff_id,
                                           role=actor.role, outcome="denied", reason_code="HOSPITAL")
                raise AuthorizationError("Établissement non autorisé")
            return actor

        return dep

    def require_mfa(self) -> Callable[..., Actor]:
        get_actor = self.current_actor()

        def dep(request: Request) -> Actor:
            actor = get_actor(request)
            if not actor.mfa_satisfied:
                raise AuthenticationError("Second facteur requis", code="MFA_REQUIRED")
            return actor

        return dep

    def require_permission(self, permission: Permission) -> Callable[..., Actor]:
        get_actor = self.require_mfa()

        def dep(request: Request) -> Actor:
            actor = get_actor(request)
            try:
                require_permission(actor.role, permission)
            except AuthorizationError:
                self.services.audit.record(
                    AuditAction.ACCESS_DENIED, actor=actor.staff_id, role=actor.role,
                    outcome="denied", reason_code=permission.value,
                )
                raise
            return actor

        return dep

    def require_roles(self, *roles: Role) -> Callable[..., Actor]:
        get_actor = self.require_mfa()
        allowed = set(roles)

        def dep(request: Request) -> Actor:
            actor = get_actor(request)
            if actor.role not in allowed:
                self.services.audit.record(
                    AuditAction.ACCESS_DENIED, actor=actor.staff_id, role=actor.role,
                    outcome="denied", reason_code="ROLE_NOT_ALLOWED",
                )
                raise AuthorizationError("Rôle non autorisé pour cette route")
            return actor

        return dep

    def anti_replay(self) -> Callable[..., None]:
        def dep(request: Request) -> None:
            nonce = request.headers.get("X-Request-Id")
            timestamp = request.headers.get("X-Timestamp")
            if not nonce or timestamp is None:
                raise InputValidationError("En-têtes X-Request-Id / X-Timestamp requis")
            try:
                self.services.replay.check(nonce, timestamp)
            except SecurityError as exc:
                if exc.code == "REPLAY_DETECTED":
                    self.services.audit.record(
                        AuditAction.REPLAY_BLOCKED, actor="unknown", role="unknown",
                        outcome="blocked", reason_code="REPLAY_DETECTED",
                    )
                raise

        return dep


def install_exception_handlers(app: FastAPI) -> None:
    """Convertit les SecurityError en réponses normalisées sans fuite d'information."""

    async def handler(request: Request, exc: SecurityError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_response())

    app.add_exception_handler(SecurityError, handler)
