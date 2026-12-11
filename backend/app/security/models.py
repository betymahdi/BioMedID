"""Modèles de domaine partagés par la couche sécurité (partie E2).

Ces dataclasses décrivent les objets manipulés par les contrôles de sécurité.
Elles n'imposent pas de schéma de base de données : E4 reste libre de son
stockage SQLite tant que les champs nécessaires sont conservés (voir
``docs/CONTRATS_SECURITE.md``).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from backend.app.security.rbac import Role


class AccountStatus(str, Enum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class TemplateStatus(str, Enum):
    """Cycle de vie d'une référence biométrique (SEC-11).

    Seules les références ``ACTIVE`` participent à la recherche 1:N.
    """

    ACTIVE = "active"
    SUSPENDED = "suspended"
    REVOKED = "revoked"


@dataclass(frozen=True)
class StaffAccount:
    """Compte professionnel (table ``staff``). Aucun secret en clair n'y figure :
    ``password_hash`` est un hachage argon2 et ``mfa_secret_encrypted`` est le
    secret TOTP chiffré au repos."""

    staff_id: str
    role: Role
    password_hash: str
    mfa_secret_encrypted: bytes
    hospital_id: str = "HOP_DEMO"
    status: AccountStatus = AccountStatus.ACTIVE


@dataclass(frozen=True)
class Actor:
    """Acteur authentifié pour la durée d'une requête.

    Construit à partir d'un jeton de session vérifié. ``mfa_satisfied`` indique
    que le second facteur TOTP a été validé pour cette session.
    """

    staff_id: str
    role: Role
    mfa_satisfied: bool = False
    hospital_id: str = "HOP_DEMO"
    session_id: str = ""
