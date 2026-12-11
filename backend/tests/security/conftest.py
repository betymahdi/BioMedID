"""Fixtures communes aux tests de sécurité (partie E2).

Garantit que la racine du dépôt est sur ``sys.path`` pour que
``import backend.app.security...`` fonctionne quelle que soit l'invocation de
pytest, et fournit des objets de test réutilisables (paramètres éphémères,
base SQLite en mémoire, horloge figée).
"""
from __future__ import annotations

import pathlib
import sys

import pytest

# Racine du dépôt (…/BioMed) pour les imports en paquet-espace de noms.
_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from backend.app.security.config import SecuritySettings


@pytest.fixture()
def settings() -> SecuritySettings:
    """Paramètres de sécurité éphémères (clés aléatoires, aucune variable d'env)."""
    return SecuritySettings.for_testing()
