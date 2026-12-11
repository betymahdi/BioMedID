"""S11 — Dépendances FastAPI : garde de rôle, anti-rejeu, jeton manquant."""
import time
from typing import Annotated

import pyotp
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.app.security.access import SecurityServices
from backend.app.security.auth import create_staff_account
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.deps import (
    SecurityDeps,
    client_ip,
    install_exception_handlers,
)
from backend.app.security.models import Actor
from backend.app.security.rbac import Role

PASSWORD = "Depend-Test-123"


def _ctx():
    settings = SecuritySettings.for_testing()
    conn = open_security_db(":memory:")
    services = SecurityServices.build(conn, settings)
    deps = SecurityDeps(services)
    secrets = {
        r: create_staff_account(conn, settings, staff_id=f"STF_{r.value}", role=r, password=PASSWORD)
        for r in (Role.DOCTOR, Role.EMERGENCY_AGENT)
    }
    app = FastAPI()
    install_exception_handlers(app)

    @app.get("/role")
    def role_route(actor: Annotated[Actor, Depends(deps.require_roles(Role.DOCTOR))]) -> dict:
        return {"ok": actor.role.value}

    @app.post("/replay")
    def replay_route(_n: Annotated[None, Depends(deps.anti_replay())]) -> dict:
        return {"ok": True}

    return TestClient(app), services, secrets


def _login(client, services, secrets, role):
    staff_id = f"STF_{role.value}"
    now = time.time()
    partial = services.auth.start_login(staff_id, PASSWORD, now=now)
    full = services.auth.complete_login(partial, pyotp.TOTP(secrets[role]).at(int(now)), now=now)
    return full


def _h(token, nonce="n1"):
    return {"Authorization": f"Bearer {token}", "X-Request-Id": nonce, "X-Timestamp": str(time.time())}


def test_jeton_manquant_401():
    client, _, _ = _ctx()
    assert client.get("/role").status_code == 401


def test_role_autorise_et_refuse():
    client, services, secrets = _ctx()
    doctor = _login(client, services, secrets, Role.DOCTOR)
    agent = _login(client, services, secrets, Role.EMERGENCY_AGENT)
    assert client.get("/role", headers=_h(doctor)).status_code == 200
    r = client.get("/role", headers=_h(agent))
    assert r.status_code == 403
    # Le refus est audité.
    assert any(e["action"] == "access_denied" for e in services.audit.read_events(Role.AUDITOR))


def test_anti_replay_entetes_manquants_422():
    client, services, secrets = _ctx()
    doctor = _login(client, services, secrets, Role.DOCTOR)
    r = client.post("/replay", headers={"Authorization": f"Bearer {doctor}"})
    assert r.status_code == 422


def test_anti_replay_rejeu_409_et_audite():
    client, services, secrets = _ctx()
    doctor = _login(client, services, secrets, Role.DOCTOR)
    h = _h(doctor, nonce="meme-nonce")
    assert client.post("/replay", headers=h).status_code == 200
    r = client.post("/replay", headers=h)
    assert r.status_code == 409
    assert any(e["action"] == "replay_blocked" for e in services.audit.read_events(Role.AUDITOR))


def test_client_ip_sans_client():
    from types import SimpleNamespace

    assert client_ip(SimpleNamespace(client=None)) == "unknown"
