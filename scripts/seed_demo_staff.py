"""Crée 5 comptes de personnel fictifs (un par rôle) pour la démo BioMed-ID.

Les mots de passe et secrets TOTP sont **générés aléatoirement à l'exécution**,
écrits uniquement dans un fichier **ignoré par Git**
(``secrets/``). Ils ne sont jamais committés.

Usage :
    # définir les secrets d'environnement (voir .env.example) puis :
    python scripts/seed_demo_staff.py

Nécessite APP_MASTER_KEY, AUDIT_HMAC_KEY, SESSION_SECRET dans l'environnement
(un fichier .env local est chargé s'il existe).
"""
from __future__ import annotations

import os
import pathlib
import secrets
import sqlite3
import sys

_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from backend.app.security.auth import create_staff_account, provisioning_uri
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.rbac import Role

DEMO_ACCOUNTS = {
    Role.ENROLLMENT_AGENT: "STF_enrollment",
    Role.EMERGENCY_AGENT: "STF_emergency",
    Role.DOCTOR: "STF_doctor",
    Role.ADMIN: "STF_admin",
    Role.AUDITOR: "STF_auditor",
}


def load_dotenv(path: pathlib.Path) -> dict[str, str]:
    """Charge un .env local minimal (KEY=VALUE) sans dépendance externe."""
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip()
    return env


def seed_demo_staff(conn: sqlite3.Connection, settings: SecuritySettings) -> list[dict]:
    """Crée les comptes de démo et renvoie leurs identifiants (à afficher une fois)."""
    creds = []
    for role, staff_id in DEMO_ACCOUNTS.items():
        password = secrets.token_urlsafe(12)
        totp_secret = create_staff_account(
            conn, settings, staff_id=staff_id, role=role, password=password
        )
        creds.append(
            {
                "staff_id": staff_id,
                "role": role.value,
                "password": password,
                "totp_secret": totp_secret,
                "otpauth_uri": provisioning_uri(totp_secret, account_name=staff_id),
            }
        )
    return creds


def _format_credentials(creds: list[dict]) -> str:
    lines = [
        "# IDENTIFIANTS DE DÉMO BioMed-ID — NE PAS COMMITTER, NE PAS PARTAGER",
        "# Générés localement pour cet exercice uniquement.",
        "",
    ]
    for c in creds:
        lines += [
            f"[{c['role']}] {c['staff_id']}",
            f"  mot de passe : {c['password']}",
            f"  secret TOTP  : {c['totp_secret']}",
            f"  otpauth      : {c['otpauth_uri']}",
            "",
        ]
    return "\n".join(lines)


def main() -> int:
    env = {**load_dotenv(_ROOT / ".env")}
    merged = {**env, **os.environ}
    try:
        settings = SecuritySettings.from_env(merged)
    except Exception as exc:  # noqa: BLE001
        print(f"Configuration manquante : {exc}", file=sys.stderr)
        print("Définir APP_MASTER_KEY, AUDIT_HMAC_KEY, SESSION_SECRET (voir .env.example).", file=sys.stderr)
        return 2

    out_dir = _ROOT / "secrets"
    out_dir.mkdir(exist_ok=True, mode=0o700)
    out_file = out_dir / "demo_staff_credentials.txt"
    if out_file.exists():
        print("Identifiants de démonstration déjà présents. Aucun changement.", file=sys.stderr)
        return 1
    conn = open_security_db(settings.db_path)
    try:
        creds = seed_demo_staff(conn, settings)
    except sqlite3.IntegrityError:
        print("Des comptes existent déjà. Conservez la base et ses clés.", file=sys.stderr)
        return 1
    finally:
        conn.close()

    fd = os.open(out_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as destination:
        destination.write(_format_credentials(creds))
    print(f"\nIdentifiants écrits dans : {out_file} (ignoré par Git)")
    print("Base de sécurité initialisée :", settings.db_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
