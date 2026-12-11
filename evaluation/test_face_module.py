
from pathlib import Path
from backend.app.biometrics.face_decision import decide_face
from backend.app.biometrics.face import (
    FaceEngine,
    FaceError,
    compare_templates,
    search_gallery,
)


dataset_dir = Path("data_local")
engine = FaceEngine()

gallery = []
correct_count = 0
test_count = 0


def read_image(image_path):
    return image_path.read_bytes()


# 1. Enrôlement
for subject_dir in sorted(dataset_dir.glob("subject_*")):
    reference_path = subject_dir / "InNormal.png"

    if not reference_path.is_file():
        continue

    template = engine.extract_template(
        read_image(reference_path),
        "image/png"
    )

    gallery.append({
        "patient_id": subject_dir.name,
        "template_bytes": template.template_bytes,
        "template_format": template.template_format,
        "engine_version": template.engine_version,
        "status": "active"
    })

    print(f"Enrôlement OK : {subject_dir.name}")

print(f"\nRéférences actives : {len(gallery)}")


# 2. Recherche 1:N avec les yeux fermés
for subject_dir in sorted(dataset_dir.glob("subject_*")):
    image_path = subject_dir / "InE.png"

    if not image_path.is_file():
        continue

    try:
        query_template = engine.extract_template(
            read_image(image_path),
            "image/png"
        )

        ranking = search_gallery(
            query_template.template_bytes,
            gallery
        )
        decision_result = decide_face(
            scores=ranking,
            similarity_threshold=0.6102,
            ambiguity_margin=0.05
        )

        print(
            f"Décision : {decision_result.decision} | "
            f"Candidat : {decision_result.candidate_id} | "
            f"Motif : {decision_result.reason_code}"
        )
        if not ranking:
            print("Galerie vide")
            continue

        best_candidate = ranking[0]
        correct = (
            best_candidate.patient_id == subject_dir.name
        )

        test_count += 1
        correct_count += int(correct)

        print(
            f"{subject_dir.name} → "
            f"{best_candidate.patient_id} | "
            f"Score : {best_candidate.raw_score:.4f} | "
            f"Correct : {correct}"
        )

    except FaceError as error:
        print(
            f"Erreur {subject_dir.name}: "
            f"{error.code} - {error}"
        )


print("\n--- BILAN ---")
print(f"Tests : {test_count}")
print(f"Classements corrects : {correct_count}")

if test_count:
    print(
        f"Rang-1 : "
        f"{correct_count / test_count * 100:.2f}%"
    )
