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


def test_secret_trop_court_refuse():
    env = _env(SESSION_SECRET=base64.b64encode(b"court").decode())
    with pytest.raises(ConfigurationError):
        SecuritySettings.from_env(env)


def test_duree_non_entiere_refusee():
    env = _env(SESSION_TTL_SECONDS="pas-un-entier")
    with pytest.raises(ConfigurationError):
        SecuritySettings.from_env(env)


def test_durees_personnalisees():
    s = SecuritySettings.from_env(_env(NONCE_TTL_SECONDS="45", MAX_FAILED_ATTEMPTS="3"))
    assert s.nonce_ttl_seconds == 45
    assert s.max_failed_attempts == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"keyring": {}},
        {"active_key_version": "absente"},
        {"keyring": {"v1": b"trop court"}},
        {"audit_hmac_key": b"court"},
        {"session_secret": b"court"},
    ],
)
def test_post_init_rejette_les_parametres_invalides(kwargs):
    base = {
        "keyring": {"v1": b"A" * 32},
        "active_key_version": "v1",
        "audit_hmac_key": b"B" * 32,
        "session_secret": b"C" * 32,
    }
    base.update(kwargs)
    with pytest.raises(ConfigurationError):
        SecuritySettings(**base)
