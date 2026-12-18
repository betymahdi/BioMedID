"""Orchestration de la recherche autorisée — brique réutilisable pour E4.

``run_authorized_search`` enchaîne, dans l'ordre imposé par SEC-13 :

    anti-rejeu -> autorisation médicale (consommée) -> déchiffrement transitoire
    des références ACTIVES -> moteur biométrique E3 (injecté) -> audit

Le moteur E3 est **injecté** (``engine_runner``) : la couche sécurité ne dépend
pas de ``torch``/``facenet``, et un test peut prouver que le moteur **n'est
jamais appelé** sans autorisation valide (le refus survient avant).

Seules les références ``status == "active"`` sont déchiffrées (SEC-11) : un
gabarit suspendu ou révoqué ne participe pas au 1:N.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from backend.app.security.audit import AuditAction, AuditLogger
from backend.app.security.auth import AuthService
from backend.app.security.authorizations import AuthorizationService
from backend.app.security.config import SecuritySettings
from backend.app.security.crypto import TemplateCrypto
from backend.app.security.errors import InputValidationError
from backend.app.security.models import Actor
from backend.app.security.replay import ReplayGuard

# Un moteur biométrique E4/E3 : reçoit les références déchiffrées, renvoie une
# réponse minimale (identity_status "unconfirmed"). Aucune biométrie en sortie.
EngineRunner = Callable[..., dict[str, Any]]


class SupportsSecurityServices(Protocol):
    auth: AuthService
    authz: AuthorizationService
    replay: ReplayGuard
    crypto: TemplateCrypto
    audit: AuditLogger
    settings: SecuritySettings


@dataclass
class SecurityServices:
    """Point de câblage unique des services de sécurité (pour E4 et les tests)."""

    conn: sqlite3.Connection
    settings: SecuritySettings
    audit: AuditLogger
    auth: AuthService
    authz: AuthorizationService
    replay: ReplayGuard
    crypto: TemplateCrypto

    @classmethod
    def build(cls, conn: sqlite3.Connection, settings: SecuritySettings) -> SecurityServices:
        audit = AuditLogger(conn, settings)
        services = cls(
            conn=conn,
            settings=settings,
            audit=audit,
            auth=AuthService(conn, settings, audit),
            authz=AuthorizationService(conn, settings, audit),
            replay=ReplayGuard(conn, settings),
            crypto=TemplateCrypto(settings),
        )
        # Défense en profondeur : purge (auditée) des autorisations héritées sans
        # agent/hôpital. Idempotent : no-op sur une base déjà conforme.
        services.authz.revoke_incomplete_authorizations()
        return services


def decrypt_active_references(crypto: TemplateCrypto, encrypted_records: list[dict]) -> list[dict]:
    """Déchiffre les références ACTIVES vers le format d'entrée du moteur E3.

    Les statuts suspendu/révoqué sont exclus (SEC-11). Le déchiffrement est
    transitoire ; l'appelant ne doit pas conserver les gabarits en clair.
    """
    active: list[dict] = []
    for rec in encrypted_records:
        if rec.get("status") != "active":
            continue
        template_bytes = crypto.decrypt_template(
            encrypted_blob=rec["encrypted_blob"],
            crypto_nonce=rec["crypto_nonce"],
            key_version=rec["key_version"],
            patient_id=rec["patient_id"],
            modality=rec["modality"],
            template_format=rec["template_format"],
            engine_version=rec["engine_version"],
        )
        active.append(
            {
                "patient_id": rec["patient_id"],
                "status": "active",
                "template_bytes": template_bytes,
                "template_format": rec["template_format"],
                "engine_version": rec["engine_version"],
            }
        )
    return active


def run_authorized_search(
    services: SecurityServices,
    *,
    agent: Actor,
    case_id: str,
    gallery_id: str,
    authorization_id: str,
    nonce: str,
    timestamp: float,
    encrypted_records: list[dict],
    engine_runner: EngineRunner,
    now: float | None = None,
) -> dict:
    """Exécute une recherche 1:N autorisée. Refuse AVANT le moteur si non autorisée."""
    # 1. Anti-rejeu (nonce + horodatage).
    services.replay.check(nonce, timestamp, actor=agent.staff_id, now=now)
    # 2. Autorisation médicale valide + consommation atomique (RBAC agent inclus).
    services.authz.require_search_authorization(case_id, authorization_id, agent, now=now)
    # 3. Déchiffrement transitoire des références ACTIVES uniquement.
    active_references = decrypt_active_references(services.crypto, encrypted_records)
    active_patient_ids = {ref["patient_id"] for ref in active_references}
    # 4. Moteur biométrique E3 (injecté). Jamais atteint si l'étape 2 a refusé.
    result = engine_runner(
        active_references=active_references,
        case_id=case_id,
        gallery_id=gallery_id,
        authorization_id=authorization_id,
    )
    candidate_id = result.get("candidate_id")
    decision = str(result.get("decision", "inconclusive"))
    # 4bis. Rejet EXPLICITE d'une décision de moteur hors vocabulaire : la décision
    #       1:N est binaire (`candidate`/`inconclusive`) ; la nuance (ambigu,
    #       désaccord) passe par `reason_code`. On refuse tôt et clairement plutôt
    #       que de laisser `record_search_result` échouer de façon incidente.
    if decision not in {"candidate", "inconclusive"}:
        raise InputValidationError(
            f"Décision de moteur invalide : {decision!r} (attendu 'candidate' ou 'inconclusive')"
        )
    # 5. Provenance (§3.d) : enregistrer côté serveur le résultat réellement
    #    obtenu, pour que l'accès résumé ne puisse viser qu'un candidat de CE
    #    dossier, consentant (présent dans la galerie active).
    services.authz.record_search_result(
        agent, case_id, authorization_id=authorization_id,
        candidate_id=candidate_id, decision=decision,
        candidate_consent=candidate_id in active_patient_ids,
        now=now,
    )
    # 6. Audit du résultat (sans aucune donnée biométrique).
    services.audit.record(
        AuditAction.SEARCH_PERFORMED,
        actor=agent.staff_id,
        role=agent.role,
        outcome=decision,
        reason_code=result.get("reason_code"),
        case_id=case_id,
        authorization_id=authorization_id,
        object_ref=candidate_id,
    )
    return result
