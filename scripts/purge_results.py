"""Entretien hors ligne de la démo. Simulation par défaut, écriture avec --apply."""
import argparse
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from backend.app.security.authorizations import RESULT_TTL_SECONDS
from scripts.seed_demo_staff import load_dotenv


def purge(security_db: Path, app_db: Path, *, now: float, apply: bool = False) -> int:
    if not security_db.is_file() or not app_db.is_file() or security_db.samefile(app_db):
        raise ValueError("Deux bases distinctes et existantes sont nécessaires.")
    cutoff = now - RESULT_TTL_SECONDS
    with closing(sqlite3.connect(security_db)) as db, db:
        db.execute("ATTACH DATABASE ? AS hospital", (str(app_db),))
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        db.execute("CREATE TEMP TABLE expired AS SELECT case_id FROM authorized_search_results WHERE recorded_at <= ?",
                   (cutoff,))
        count = db.execute("SELECT COUNT(*) FROM expired").fetchone()[0]
        if apply:
            db.execute("UPDATE hospital.emergency_cases SET candidate_id=NULL, outcome=NULL, degraded_reason=NULL "
                       "WHERE case_id IN (SELECT case_id FROM expired)")
            db.execute("DELETE FROM summary_access_grants WHERE granted_at <= ? OR case_id IN (SELECT case_id FROM expired)",
                       (cutoff,))
            db.execute("DELETE FROM authorized_search_results WHERE recorded_at <= ?", (cutoff,))
        return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    env = load_dotenv(root / ".env")
    count = purge(root / env.get("SECURITY_DB_PATH", "biomedid_security.db"),
                  root / env.get("APP_DB_PATH", "biomedid_app.db"), now=time.time(), apply=args.apply)
    print("Purge effectuée." if args.apply else "Simulation sans suppression.", count, "résultat(s) expiré(s).")


if __name__ == "__main__":
    main()
