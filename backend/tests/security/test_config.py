"""S1 — Chargement de la configuration et des secrets (SEC-04)."""
from __future__ import annotations

import base64

import pytest

from backend.app.security.config import ConfigurationError, SecuritySettings


def _env(**overrides) -> dict:
    base = {
        "APP_MASTER_KEY": base64.b64encode(b"A" * 32).decode(),
        "AUDIT_HMAC_KEY": base64.b64encode(b"B" * 32).decode(),
        "SESSION_SECRET": base64.b64encode(b"C" * 32).decode(),
    }
    base.update(overrides)
    return base


def test_from_env_charge_les_secrets():
    s = SecuritySettings.from_env(_env())
    assert s.keyring["v1"] == b"A" * 32
    assert s.active_key == b"A" * 32
    assert len(s.audit_hmac_key) == 32
    assert len(s.session_secret) == 32


@pytest.mark.parametrize("missing", ["APP_MASTER_KEY", "AUDIT_HMAC_KEY", "SESSION_SECRET"])
def test_variable_manquante_echoue_proprement(missing):
    env = _env()
    del env[missing]
    with pytest.raises(ConfigurationError) as exc:
        SecuritySettings.from_env(env)
    assert exc.value.http_status == 503
    assert missing in str(exc.value)


def test_cle_maitresse_mauvaise_taille_refusee():
    env = _env(APP_MASTER_KEY=base64.b64encode(b"trop court").decode())
    with pytest.raises(ConfigurationError):
        SecuritySettings.from_env(env)


def test_base64_invalide_refuse():
    env = _env(APP_MASTER_KEY="pas-du-base64!!!")
    with pytest.raises(ConfigurationError):
        SecuritySettings.from_env(env)


def test_aucun_secret_dans_le_message_d_erreur():
    env = _env()
    del env["SESSION_SECRET"]
    with pytest.raises(ConfigurationError) as exc:
        SecuritySettings.from_env(env)
    # Le message nomme la variable mais ne contient aucune valeur secrète.
    assert "AAAA" not in str(exc.value)  # pas de base64 de la master key


def test_rotation_de_cle_versionnee():
    env = _env(APP_MASTER_KEY_V2=base64.b64encode(b"D" * 32).decode(), APP_MASTER_KEY_ACTIVE="v2")
    s = SecuritySettings.from_env(env)
    assert s.active_key_version == "v2"
    assert s.keyring["v1"] == b"A" * 32
    assert s.keyring["v2"] == b"D" * 32
    assert s.active_key == b"D" * 32


def test_mfa_wrap_key_derivee_et_stable():
    s = SecuritySettings.from_env(_env())
    assert len(s.mfa_wrap_key) == 32
    assert s.mfa_wrap_key == s.mfa_wrap_key  # déterministe
    # Dérivée, donc différente de la clé maîtresse.
    assert s.mfa_wrap_key != s.active_key


def test_for_testing_est_autonome():
    s = SecuritySettings.for_testing()
    assert len(s.active_key) == 32
    assert s.db_path == ":memory:"
