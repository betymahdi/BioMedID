"""Contrôle d'accès par rôle (RBAC) — SEC-02, EF-09.

Cinq profils professionnels (cahier des charges 3.1) et une matrice de
permissions à **refus par défaut** : une permission non listée est refusée.

La gestion des références est **séparée en deux permissions** (usecase §3.e) :
``manage_references_enrollment`` (créer/mettre à jour, agent d'enrôlement) et
``manage_references_admin`` (suspendre/révoquer/supprimer, administrateur). Un
agent d'enrôlement ne peut donc pas révoquer, ni l'admin créer une référence.

Matrice (3.1.2) — « Oui » signifie permission métier accordée (les contrôles de
cas/ressource et d'autorisation médicale sont vérifiés en plus, ailleurs) :

| Rôle               | Enrôler | Rech. 1:N | Autoriser | Résumé | Comptes | Réf.(enrôl.) | Réf.(admin) | Audit |
|--------------------|:-------:|:---------:|:---------:|:------:|:-------:|:------------:|:-----------:|:-----:|
| enrollment_agent   |   Oui   |    Non    |    Non    |  Non   |   Non   |     Oui      |     Non     |  Non  |
| emergency_agent    |   Non   |   Oui*    |    Non    |  Non   |   Non   |     Non      |     Non     |  Non  |
| doctor             |   Non   |    Non    |    Oui    | Oui**  |   Non   |     Non      |     Non     |  Non  |
| admin              |   Non   |    Non    |    Non    |  Non   |   Oui   |     Non      |     Oui     |  Non  |
| auditor            |   Non   |    Non    |    Non    |  Non   |   Non   |     Non      |     Non     |  Oui  |

\\* Recherche 1:N uniquement avec une autorisation médicale valide (voir
:mod:`backend.app.security.authorizations`).
\\** Résumé médical : seconde décision distincte du médecin (SEC-14).
"""
from __future__ import annotations

from enum import Enum

from backend.app.security.errors import AuthorizationError


class Role(str, Enum):
    ENROLLMENT_AGENT = "enrollment_agent"
    EMERGENCY_AGENT = "emergency_agent"
    DOCTOR = "doctor"
    ADMIN = "admin"
    AUDITOR = "auditor"


class Permission(str, Enum):
    ENROLL = "enroll"                              # enrôler/mettre à jour un patient
    SEARCH_1N = "search_1n"                        # lancer une recherche 1:N
    AUTHORIZE_SEARCH = "authorize_search"          # émettre une autorisation médicale
    ACCESS_MEDICAL_SUMMARY = "access_medical_summary"  # seconde décision : résumé
    MANAGE_ACCOUNTS = "manage_accounts"            # comptes / rôles / statut staff
    # Gestion des références biométriques — séparée en deux permissions (usecase §3.e) :
    MANAGE_REFERENCES_ENROLLMENT = "manage_references_enrollment"  # enrôlement : créer/mettre à jour une référence (agent d'enrôlement)
    MANAGE_REFERENCES_ADMIN = "manage_references_admin"            # administration : suspendre/révoquer/supprimer (admin)
    READ_AUDIT = "read_audit"                      # consulter les journaux expurgés


# Refus par défaut : seul ce qui est listé est permis.
ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ENROLLMENT_AGENT: frozenset({Permission.ENROLL, Permission.MANAGE_REFERENCES_ENROLLMENT}),
    Role.EMERGENCY_AGENT: frozenset({Permission.SEARCH_1N}),
    Role.DOCTOR: frozenset({Permission.AUTHORIZE_SEARCH, Permission.ACCESS_MEDICAL_SUMMARY}),
    Role.ADMIN: frozenset({Permission.MANAGE_ACCOUNTS, Permission.MANAGE_REFERENCES_ADMIN}),
    Role.AUDITOR: frozenset({Permission.READ_AUDIT}),
}


def _as_role(role: Role | str) -> Role | None:
    if isinstance(role, Role):
        return role
    try:
        return Role(role)
    except ValueError:
        return None  # rôle inconnu -> aucune permission (refus par défaut)


def permissions_for(role: Role | str) -> frozenset[Permission]:
    resolved = _as_role(role)
    if resolved is None:
        return frozenset()
    return ROLE_PERMISSIONS.get(resolved, frozenset())


def has_permission(role: Role | str, permission: Permission) -> bool:
    """Refus par défaut : renvoie True seulement si la permission est accordée."""
    return permission in permissions_for(role)


def require_permission(role: Role | str, permission: Permission) -> None:
    """Lève :class:`AuthorizationError` (HTTP 403) si le rôle n'a pas la permission."""
    if not has_permission(role, permission):
        raise AuthorizationError(
            f"Le rôle n'autorise pas l'action demandée ({permission.value})"
        )
