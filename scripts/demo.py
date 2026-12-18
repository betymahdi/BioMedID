"""Démonstration locale, sans écrasement de clés ou de comptes existants."""
import argparse
import base64
import os
import secrets
from pathlib import Path

import uvicorn

from scripts import seed_demo_staff

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("APP_MASTER_KEY", "AUDIT_HMAC_KEY", "SESSION_SECRET", "BIOHASH_HOSPITAL_KEY")


def initialize():
    destinations = (".env", "biomedid_security.db", "biomedid_app.db", "secrets/demo_staff_credentials.txt",
                    "secrets/biohash_hospital.key")
    if any((ROOT / name).exists() for name in destinations):
        raise SystemExit("Une configuration ou une base existe déjà. Aucun remplacement.")
    if any(key in os.environ for key in (*KEYS, "SECURITY_DB_PATH", "APP_DB_PATH", "APP_MASTER_KEY_ACTIVE")):
        raise SystemExit("Utilisez une session de terminal sans clés ni chemins de base préconfigurés.")
    fd = os.open(ROOT / ".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as dst:
        for key in KEYS:
            dst.write(f"{key}={base64.b64encode(secrets.token_bytes(32)).decode()}\n")
    return seed_demo_staff.main()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--init", action="store_true", help="Générer les secrets et les cinq comptes puis quitter")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    os.chdir(ROOT)
    os.umask(0o077)
    if args.init:
        return initialize()
    env = seed_demo_staff.load_dotenv(ROOT / ".env")
    if not all(key in env for key in KEYS):
        raise SystemExit("Configuration locale absente ou incomplète. Voir le README.")
    for name, value in env.items():
        if name in KEYS or name in {"SECURITY_DB_PATH", "APP_DB_PATH"}:
            if name in os.environ and os.environ[name] != value:
                raise SystemExit(f"Configuration contradictoire pour {name}.")
            os.environ[name] = value
    for name, default in (("SECURITY_DB_PATH", "biomedid_security.db"), ("APP_DB_PATH", "biomedid_app.db")):
        os.environ[name] = env.get(name, default)
    if not Path(os.environ["SECURITY_DB_PATH"]).is_file():
        raise SystemExit("Base de sécurité absente. Voir le README.")
    weights = ROOT / ".venv" / "torch"
    if weights.is_dir():
        os.environ.setdefault("TORCH_HOME", str(weights))
    uvicorn.run("backend.app.api.main:build_default_app", factory=True,
                host="127.0.0.1", port=args.port, access_log=False, ws="none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
