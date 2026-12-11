"""S7 — Anti-rejeu des requêtes sensibles (SEC-06). Test T04."""
from __future__ import annotations

import time

import pytest

from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.errors import InputValidationError, ReplayError
from backend.app.security.replay import ReplayGuard, hash_nonce


def _guard():
    conn = open_security_db(":memory:")
    return ReplayGuard(conn, SecuritySettings.for_testing()), conn


def test_premier_nonce_accepte():
    guard, _ = _guard()
    guard.check("nonce-1", time.time(), actor="STF_ag")


def test_nonce_rejoue_refuse():
    guard, _ = _guard()
    now = time.time()
    guard.check("nonce-1", now)
    with pytest.raises(ReplayError) as exc:
        guard.check("nonce-1", now)
    assert exc.value.code == "REPLAY_DETECTED"


def test_nonce_stocke_hache():
    guard, conn = _guard()
    guard.check("secret-nonce", time.time())
    rows = [r["nonce_hash"] for r in conn.execute("SELECT nonce_hash FROM request_nonces").fetchall()]
    assert "secret-nonce" not in rows  # pas en clair
    assert hash_nonce("secret-nonce") in rows


def test_horodatage_perime_refuse():
    guard, _ = _guard()
    with pytest.raises(ReplayError):
        guard.check("nonce-x", time.time() - 10_000)


def test_horodatage_futur_refuse():
    guard, _ = _guard()
    with pytest.raises(ReplayError):
        guard.check("nonce-y", time.time() + 10_000)


def test_nonce_manquant_refuse():
    guard, _ = _guard()
    with pytest.raises(InputValidationError):
        guard.check("", time.time())


def test_purge_des_nonces_expires():
    guard, conn = _guard()
    settings = SecuritySettings.for_testing()
    past = time.time() - settings.nonce_ttl_seconds - 10
    guard.check("vieux", past + 1, now=past)  # expirera vite
    assert conn.execute("SELECT COUNT(*) AS n FROM request_nonces").fetchone()["n"] == 1
    removed = guard.purge(time.time())
    assert removed == 1
    assert conn.execute("SELECT COUNT(*) AS n FROM request_nonces").fetchone()["n"] == 0
