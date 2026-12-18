"""S5 — Matrice RBAC, refus par défaut (SEC-02, EF-09). Test T02."""
from __future__ import annotations

import pytest

from backend.app.security.errors import AuthorizationError
from backend.app.security.rbac import (
    Permission,
    Role,
    has_permission,
    require_permission,
)

# Matrice attendue écrite INDÉPENDAMMENT de l'implémentation (cahier 3.1.2).
# True = permission accordée.
EXPECTED = {
    Role.ENROLLMENT_AGENT: {
        Permission.ENROLL: True,
        Permission.SEARCH_1N: False,
        Permission.AUTHORIZE_SEARCH: False,
        Permission.ACCESS_MEDICAL_SUMMARY: False,
        Permission.MANAGE_ACCOUNTS: False,
        Permission.MANAGE_REFERENCES_ENROLLMENT: True,
        Permission.MANAGE_REFERENCES_ADMIN: False,
        Permission.READ_AUDIT: False,
    },
    Role.EMERGENCY_AGENT: {
        Permission.ENROLL: False,
        Permission.SEARCH_1N: True,
        Permission.AUTHORIZE_SEARCH: False,
        Permission.ACCESS_MEDICAL_SUMMARY: False,
        Permission.MANAGE_ACCOUNTS: False,
        Permission.MANAGE_REFERENCES_ENROLLMENT: False,
        Permission.MANAGE_REFERENCES_ADMIN: False,
        Permission.READ_AUDIT: False,
    },
    Role.DOCTOR: {
        Permission.ENROLL: False,
        Permission.SEARCH_1N: False,
        Permission.AUTHORIZE_SEARCH: True,
        Permission.ACCESS_MEDICAL_SUMMARY: True,
        Permission.MANAGE_ACCOUNTS: False,
        Permission.MANAGE_REFERENCES_ENROLLMENT: False,
        Permission.MANAGE_REFERENCES_ADMIN: False,
        Permission.READ_AUDIT: False,
    },
    Role.ADMIN: {
        Permission.ENROLL: False,
        Permission.SEARCH_1N: False,
        Permission.AUTHORIZE_SEARCH: False,
        Permission.ACCESS_MEDICAL_SUMMARY: False,
        Permission.MANAGE_ACCOUNTS: True,
        Permission.MANAGE_REFERENCES_ENROLLMENT: False,
        Permission.MANAGE_REFERENCES_ADMIN: True,
        Permission.READ_AUDIT: False,
    },
    Role.AUDITOR: {
        Permission.ENROLL: False,
        Permission.SEARCH_1N: False,
        Permission.AUTHORIZE_SEARCH: False,
        Permission.ACCESS_MEDICAL_SUMMARY: False,
        Permission.MANAGE_ACCOUNTS: False,
        Permission.MANAGE_REFERENCES_ENROLLMENT: False,
        Permission.MANAGE_REFERENCES_ADMIN: False,
        Permission.READ_AUDIT: True,
    },
}


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("permission", list(Permission))
def test_chaque_case_de_la_matrice(role, permission):
    expected = EXPECTED[role][permission]
    assert has_permission(role, permission) is expected
    if expected:
        require_permission(role, permission)  # ne lève pas
    else:
        with pytest.raises(AuthorizationError):
            require_permission(role, permission)


def test_refus_par_defaut_role_inconnu():
    assert has_permission("intrus", Permission.SEARCH_1N) is False
    with pytest.raises(AuthorizationError):
        require_permission("intrus", Permission.SEARCH_1N)


def test_une_seule_source_de_verite():
    # Chaque rôle réel possède une entrée dans la table de permissions.
    from backend.app.security.rbac import ROLE_PERMISSIONS

    assert set(ROLE_PERMISSIONS) == set(Role)
