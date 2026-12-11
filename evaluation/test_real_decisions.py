
from pathlib import Path
from collections import Counter

from backend.app.biometrics.face import (
    FaceEngine,
    search_gallery,
    TEMPLATE_FORMAT,
    ENGINE_VERSION,
)

from backend.app.biometrics.face_decision import decide_face


root_dir = Path("data_local")
engine = FaceEngine(device="cpu")

similarity_threshold = 0.6102
ambiguity_margin = 0.05

gallery = []


# 1. Enrôlement des sujets Nexdata
for subject_dir in sorted(root_dir.glob("subject_*")):
    reference_path = subject_dir / "InNormal.png"

    template = engine.extract_template(
        reference_path.read_bytes(),
        "image/png"
    )

    gallery.append({
        "patient_id": subject_dir.name,
        "template_bytes": template.template_bytes,
        "template_format": TEMPLATE_FORMAT,
        "engine_version": ENGINE_VERSION,
        "status": "active"
    })


# 2. Recherche et décision
def evaluate_image(image_path):
    query_template = engine.extract_template(
        image_path.read_bytes(),
        "image/png"
    )

    ranking = search_gallery(
        query_template.template_bytes,
        gallery
    )

    return decide_face(
        scores=ranking,
        similarity_threshold=similarity_threshold,
        ambiguity_margin=ambiguity_margin
    )


# 3. Tester les patients connus
known_results = []

for subject_dir in sorted(root_dir.glob("subject_*")):
    image_path = subject_dir / "OutE.png"

    result = evaluate_image(image_path)
    correct = (
        result.decision == "candidate"
        and result.candidate_id == subject_dir.name
    )

    known_results.append(correct)

    print(
        f"CONNU {subject_dir.name} | "
        f"{result.decision} | "
        f"{result.candidate_id} | "
        f"Correct : {correct}"
    )


# 4. Tester les patients inconnus
unknown_results = []
unknown_dir = root_dir / "yale_unknown/test"

for image_path in sorted(unknown_dir.rglob("*.png")):
    result = evaluate_image(image_path)

    unknown_results.append(result.decision)

    print(
        f"INCONNU {image_path.name} | "
        f"{result.decision} | "
        f"Motif : {result.reason_code}"
    )


# 5. Bilan
unknown_counts = Counter(unknown_results)

print("\n========== BILAN ==========")
print(f"Connus corrects : {sum(known_results)}/{len(known_results)}")
print(f"Inconnus rejetés : {unknown_counts['inconclusive']}/{len(unknown_results)}")
print(f"Inconnus acceptés : {unknown_counts['candidate']}")
