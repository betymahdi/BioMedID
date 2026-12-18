"""Contrôle de la mise à niveau sans remplacement des bases de simulation."""
import sqlite3

from sqlalchemy import select

from backend.app.db.base import open_app_db
from backend.app.db.models import EmergencyCase, Patient
from backend.app.security.db import open_security_db


def test_reouverture_des_deux_bases(tmp_path):
    app = str(tmp_path / "app.db")
    security = str(tmp_path / "sec.db")
    conn = sqlite3.connect(app)
    conn.executescript("""
        CREATE TABLE patients (patient_id TEXT PRIMARY KEY, hospital_id TEXT, status TEXT, created_at REAL);
        INSERT INTO patients VALUES ('P','H','active',1);
        CREATE TABLE emergency_cases (case_id TEXT PRIMARY KEY, hospital_id TEXT, opened_by TEXT,
            status TEXT, candidate_id TEXT, outcome TEXT, temporary_identity_id TEXT, created_at REAL);
        INSERT INTO emergency_cases VALUES ('C','H','A','open',NULL,NULL,NULL,2);
        CREATE TABLE medical_summaries (patient_id TEXT PRIMARY KEY, allergies TEXT, treatments TEXT, vital_alerts TEXT);
    """)
    conn.close()
    conn = sqlite3.connect(security)
    conn.executescript("""
        CREATE TABLE search_authorizations (authorization_id TEXT PRIMARY KEY, case_id TEXT);
        INSERT INTO search_authorizations VALUES ('A','C');
        CREATE TABLE summary_access_grants (grant_id TEXT PRIMARY KEY, case_id TEXT);
        INSERT INTO summary_access_grants VALUES ('G','C');
    """)
    conn.close()
    for _ in range(2):
        session_factory = open_app_db(app)
        with session_factory() as session:
            assert session.get(Patient, "P").enrolled_by is None
            case = session.scalar(select(EmergencyCase))
            assert case.case_id == "C" and case.informed_at is None and case.opposed_at is None
            assert case.degraded_reason is None
        conn = open_security_db(security)
        assert conn.execute("SELECT attested_at FROM search_authorizations").fetchone()[0] is None
        assert conn.execute("SELECT authorization_id FROM summary_access_grants").fetchone()[0] is None
        conn.close()


def test_entretien_preserve_opposition_et_audit(tmp_path):
    from backend.app.security.authorizations import RESULT_TTL_SECONDS
    from scripts.purge_results import purge

    app, sec = tmp_path / "app.db", tmp_path / "security.db"
    sf = open_app_db(str(app))
    conn = open_security_db(str(sec))
    with sf() as session:
        for case_id, stamp in (("old", 1), ("recent", 10)):
            session.add(EmergencyCase(case_id=case_id, opened_by="agent", status="opposed",
                                      opposed_at=2, candidate_id="P", outcome="test"))
            conn.execute("INSERT INTO authorized_search_results VALUES (?, 'A', 'P', 'candidate', 1, ?)",
                         (case_id, stamp))
        session.commit()
    conn.execute("INSERT INTO audit_events(timestamp,actor,role,action,outcome,prev_hmac,hmac) "
                 "VALUES ('t','a','r','x','ok','p','h')")
    conn.commit()
    now = RESULT_TTL_SECONDS + 1
    assert purge(sec, app, now=now) == 1
    assert conn.execute("SELECT COUNT(*) FROM authorized_search_results").fetchone()[0] == 2
    assert purge(sec, app, now=now, apply=True) == 1
    assert purge(sec, app, now=now, apply=True) == 0
    assert conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == 1
    with sf() as session:
        case = session.get(EmergencyCase, "old")
        assert case.candidate_id is None and case.opposed_at == 2 and case.status == "opposed"
        assert session.get(EmergencyCase, "recent").candidate_id == "P"
    conn.close()
