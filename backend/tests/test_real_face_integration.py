
from pathlib import Path

import pytest

from backend.app.biometrics.face import (
    ENGINE_VERSION,
    TEMPLATE_FORMAT,
    FaceEngine,
    search_gallery,
)
from backend.app.biometrics.face_adapter import (
    build_face_scores_contract,
)
from backend.app.fusion.service import (
    run_biometric_service,
)

DATA_DIR = Path("data_local")


@pytest.fixture(scope="module")
def face_setup():
    if not DATA_DIR.is_dir():
        pytest.skip("Jeu de visages externe absent (data_local)")
    # Charger FaceNet une seule fois pour les tests
    engine = FaceEngine(device="cpu")
    gallery = []

    subject_dirs = sorted(DATA_DIR.glob("subject_*"))

    assert len(subject_dirs) == 5, (
        "Les cinq dossiers de sujets sont nécessaires"
    )

    # Enrôler les cinq personnes
    for subject_dir in subject_dirs:
        reference_path = subject_dir / "InNormal.png"

        assert reference_path.is_file(), (
            f"Image absente : {reference_path}"
        )

        template = engine.extract_template(
            reference_path.read_bytes(),
            "image/png",
        )

        gallery.append({
            "patient_id": subject_dir.name,
            "template_bytes": template.template_bytes,
            "template_format": TEMPLATE_FORMAT,
            "engine_version": ENGINE_VERSION,
            "status": "active",
        })

    return engine, gallery


def identify_image(engine, gallery, image_path):
    # Nouvelle acquisition
    query_template = engine.extract_template(
        image_path.read_bytes(),
        "image/png",
    )

    # Recherche 1:N
    ranking = search_gallery(
        query_template.template_bytes,
        gallery,
    )

    # Conversion vers le contrat commun
    face_batch = build_face_scores_contract(
        case_id="CASE_TEST_001",
        gallery_id="HOSPITAL_TEST",
        ranking=ranking,
    )

    # Appel du service E3
    return run_biometric_service(
        case_id="CASE_TEST_001",
        gallery_id="HOSPITAL_TEST",
        face_batch=face_batch,
    )


def test_real_known_patient(face_setup):
    engine, gallery = face_setup

    image_path = DATA_DIR / "subject_01" / "OutE.png"

    assert image_path.is_file()

    result = identify_image(
        engine,
        gallery,
        image_path,
    )

    assert result.mode == "face_only"
    assert result.decision == "candidate"
    assert result.candidate_id == "subject_01"
    assert result.identity_status == "unconfirmed"

    print("\nPatient connu identifié :", result)


def test_real_unknown_patient(face_setup):
    engine, gallery = face_setup

    unknown_dir = DATA_DIR / "yale_unknown" / "test"
    unknown_images = sorted(unknown_dir.rglob("*.png"))

    assert unknown_images, (
        "Aucune image inconnue trouvée"
    )

    # Une image réelle, jamais enrôlée
    image_path = unknown_images[0]

    result = identify_image(
        engine,
        gallery,
        image_path,
    )

    assert result.mode == "face_only"
    assert result.decision == "inconclusive"
    assert result.candidate_id is None
    assert result.identity_status == "unconfirmed"

    print("\nPatient inconnu rejeté :", result)
