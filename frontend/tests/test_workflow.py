"""Parcours navigateur de démonstration sur deux bases de test isolées."""
import os
import re
import socket
import threading
import time
from pathlib import Path

import pyotp
import pytest
import uvicorn

from backend.app.api.extractors import BiometricExtractors
from backend.app.api.main import AppContext, create_app
from backend.app.biohash.config import BioHashSettings
from backend.app.db.base import open_app_db
from backend.app.emergency.service import EmergencyService
from backend.app.enrollment.service import EnrollmentService
from backend.app.security.access import SecurityServices
from backend.app.security.auth import create_staff_account
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db
from backend.app.security.rbac import Role
from backend.tests.app.test_api_smoke import PASSWORD, _fingerprint_png


@pytest.fixture()
def hospital(tmp_path):
    settings = SecuritySettings.for_testing()
    conn = open_security_db(str(tmp_path / "security.db"))
    services = SecurityServices.build(conn, settings)
    keys = {role: create_staff_account(conn, settings, staff_id="STF_"+role.value,
                                       role=role, password=PASSWORD) for role in Role}
    biohash = BioHashSettings.from_key(os.urandom(32))
    sf = open_app_db(str(tmp_path / "app.db"))
    enroll = EnrollmentService(sf, biohash, services.crypto, services.audit)
    emergency = EmergencyService(services, biohash, enroll, sf)
    app = create_app(AppContext(services, biohash, enroll, emergency, BiometricExtractors()))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{sock.getsockname()[1]}", keys
        finally:
            server.should_exit = True
            thread.join(10)
            conn.close()


def test_parcours(hospital):
    api = pytest.importorskip("playwright.sync_api")
    origin, keys = hospital
    errors = []
    portrait = os.environ.get("BIOMED_SYNTHETIC_PNG")
    finger = {"name": "test.png", "mimeType": "image/png", "buffer": _fingerprint_png()}
    with api.sync_playwright() as runtime:
        executable = os.environ.get("BIOMED_CHROME")
        if not executable and not Path(runtime.chromium.executable_path).exists():
            pytest.skip("Installez Chromium avec Playwright ou définissez BIOMED_CHROME")
        browser = runtime.chromium.launch(executable_path=executable)

        def login(role, width):
            page = browser.new_page(viewport={"width": width, "height": 900},
                                    color_scheme="dark" if width < 800 else "light")
            page.set_default_timeout(20000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("response", lambda res: errors.append(res.status) if res.status >= 400 else None)
            page.goto(origin)
            page.fill("#staff_id", "STF_"+role.value)
            page.fill("#password", PASSWORD)
            page.click("#login-form button")
            page.wait_for_selector("#totp")
            page.fill("#totp", pyotp.TOTP(keys[role]).now())
            page.click("#mfa-form button:first-child")
            page.wait_for_selector(".tab:visible")
            assert page.locator(".tab:visible").count() == 1
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            return page

        enr = login(Role.ENROLLMENT_AGENT, 390)
        assert not enr.is_visible("#enr_face")
        for key in ["identity_checked", "informed", "consent", "emergency_consent", "summary_consent"]:
            enr.check("#"+key)
        enr.click("#choices button")
        enr.set_input_files("#enr_finger", finger)
        if portrait:
            enr.set_input_files("#enr_face", Path(portrait))
        enr.select_option("select[name=blood_group]", "O+")
        enr.click("#enroll-form button:first-child")
        api.expect(enr.locator("#out")).to_contain_text("Enrôlement terminé", timeout=60000)
        patient_id = enr.input_value("#patient")
        enr.click("#rights button:first-child")
        api.expect(enr.locator("#out")).to_contain_text("Résumé · accord")
        agent = login(Role.EMERGENCY_AGENT, 768)
        agent.fill("#em_reason", "Patient inconscient, sans papiers")
        agent.click("#case-form button")
        api.expect(agent.locator("#case-info")).to_contain_text("CAS-")
        case = re.search(r"CAS-[0-9a-f]+", agent.inner_text("#case-info")).group()
        assert agent.is_disabled("#em_face")
        # Bug 1 : le sondage du statut (toutes les 3 s) ne doit pas effacer, réinitialiser
        # ni désactiver un champ en cours de saisie. On tape dans #em_reason puis on laisse
        # passer au moins un cycle de sondage et on vérifie que la saisie est intacte.
        agent.fill("#em_reason", "saisie en cours pendant le sondage")
        agent.wait_for_timeout(3500)
        assert agent.input_value("#em_reason") == "saisie en cours pendant le sondage"
        assert agent.is_enabled("#em_reason")
        doc = login(Role.DOCTOR, 1280)
        # Le motif de l'agent apparaît dans « À autoriser » (sondage 3 s).
        api.expect(doc.locator("#inbox-list")).to_contain_text(case, timeout=10000)
        doc.fill("#doc_case", case)
        doc.click("#review button")
        doc.fill("#doc_reason", "Précision fictive du médecin")
        doc.check("#unknown")
        doc.check("#necessary")
        doc.fill("#stepup", pyotp.TOTP(keys[Role.DOCTOR]).at(time.time(), counter_offset=1))
        doc.click("#authorize button")
        api.expect(doc.locator("#authorization")).to_contain_text("active")
        # L'agent se débloque seul par sondage, sans jamais saisir de code.
        api.expect(agent.locator("#em_face")).to_be_enabled(timeout=10000)
        if portrait:
            agent.set_input_files("#em_face", Path(portrait))
        else:
            agent.check("#degraded")
            agent.fill("#degraded_reason", "Visage indisponible")
        agent.set_input_files("#em_finger", finger)
        agent.click("#search button")
        api.expect(agent.locator("#case-info")).to_contain_text(patient_id, timeout=60000)
        assert agent.is_disabled("#em_face")
        doc.click("#refresh")
        doc.fill("#summary_reason", "Accès aux alertes fictives")
        doc.click("#summary button")
        api.expect(doc.locator("#alerts")).to_contain_text("O+")
        doc.click("#hide")
        assert not doc.inner_text("#alerts")
        doc.check("#notified")
        doc.check("#opposed")
        doc.on("dialog", lambda d: d.accept())
        doc.click("#followup button")
        api.expect(doc.locator("#review-info")).to_contain_text("Opposition enregistrée")
        admin = login(Role.ADMIN, 390)
        admin.fill("#adm_patient", patient_id)
        admin.click("#references button")
        api.expect(admin.locator("#out")).to_contain_text("Références mises à jour")
        audit = login(Role.AUDITOR, 1280)
        audit.click("#audit")
        api.expect(audit.locator("#events")).to_contain_text("case_opposed")
        api.expect(audit.locator("#events")).to_contain_text("authorization_activated")
        api.expect(audit.locator("#out")).to_contain_text("vérifiée")
        audit.click("#logout")
        audit.wait_for_selector("#login")
        browser.close()
    assert not errors
