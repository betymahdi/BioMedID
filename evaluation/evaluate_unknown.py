
from pathlib import Path
import csv

from backend.app.biometrics.face import (
    FaceEngine,
    FaceError,
    search_gallery,
)

root_dir = Path("data_local")
results_dir = Path("evaluation/results")
results_dir.mkdir(parents=True, exist_ok=True)

engine = FaceEngine(device="cpu")
gallery = []


def extract_image(image_path):
    result = engine.extract_template(
        image_path.read_bytes(),
        "image/png"
    )
    return result.template_bytes


def get_best_match(image_path):
    template_bytes = extract_image(image_path)
    ranking = search_gallery(template_bytes, gallery)

    if not ranking:
        raise ValueError("Galerie vide")

    return ranking[0].patient_id, ranking[0].raw_score


def evaluate_images(image_items, group_name):
    results = []
    errors = []

    for image_path, expected_id in image_items:
        try:
            candidate_id, score = get_best_match(image_path)

            results.append({
                "group": group_name,
                "image": str(image_path),
                "expected_id": expected_id,
                "candidate_id": candidate_id,
                "score": score,
                "is_known": expected_id is not None
            })

        except (FaceError, ValueError, OSError) as error:
            errors.append({
                "group": group_name,
                "image": str(image_path),
                "error": str(error)
            })

    return results, errors


# 1. Enrôlement : 5 identités connues
for subject_dir in sorted(root_dir.glob("subject_*")):
    image_path = subject_dir / "InNormal.png"

    if not image_path.is_file():
        raise FileNotFoundError(image_path)

    template_bytes = extract_image(image_path)

    gallery.append({
        "patient_id": subject_dir.name,
        "template_bytes": template_bytes,
        "template_format": "float32-l2-512-v1",
        "engine_version": "2.6.0",
        "status": "active"
    })

print(f"Patients enrôlés : {len(gallery)}")


# 2. Préparer les ensembles de validation et test
known_validation = [
    (root_dir / item["patient_id"] / "InE.png",
     item["patient_id"])
    for item in gallery
]

known_test = [
    (root_dir / item["patient_id"] / "OutE.png",
     item["patient_id"])
    for item in gallery
]

unknown_validation = [
    (image_path, None)
    for image_path in sorted(
        (root_dir / "yale_unknown/validation").rglob("*.png")
    )
]

unknown_test = [
    (image_path, None)
    for image_path in sorted(
        (root_dir / "yale_unknown/test").rglob("*.png")
    )
]

if not unknown_validation or not unknown_test:
    raise RuntimeError("Images Yale manquantes")


# 3. Calculer les scores
valid_known, errors_a = evaluate_images(
    known_validation, "validation_known"
)

valid_unknown, errors_b = evaluate_images(
    unknown_validation, "validation_unknown"
)

test_known, errors_c = evaluate_images(
    known_test, "test_known"
)

test_unknown, errors_d = evaluate_images(
    unknown_test, "test_unknown"
)

if len(valid_known) != len(known_validation):
    raise RuntimeError("Validation connue incomplète")

if not valid_unknown:
    raise RuntimeError("Aucun inconnu exploitable")


# 4. Choisir un seuil sur validation uniquement
all_scores = sorted(set(
    [item["score"] for item in valid_known + valid_unknown]
))

thresholds = [all_scores[0] - 0.001]

thresholds.extend(
    (first + second) / 2
    for first, second in zip(all_scores, all_scores[1:])
)

thresholds.append(all_scores[-1] + 0.001)


def balanced_accuracy(threshold):
    known_acceptance = sum(
        item["score"] >= threshold
        for item in valid_known
    ) / len(valid_known)

    unknown_rejection = sum(
        item["score"] < threshold
        for item in valid_unknown
    ) / len(valid_unknown)

    return (known_acceptance + unknown_rejection) / 2


# En cas d'égalité, privilégier le seuil le plus élevé
threshold = max(
    thresholds,
    key=lambda value: (balanced_accuracy(value), value)
)

print(f"\nSeuil expérimental : {threshold:.4f}")
print(
    f"Balanced accuracy validation : "
    f"{balanced_accuracy(threshold):.2%}"
)


# 5. Évaluer sans modifier le seuil
def report_results(items, title):
    accepted = sum(
        item["score"] >= threshold for item in items
    )
    rejected = len(items) - accepted

    print(f"\n{title}")
    print(f"Images exploitables : {len(items)}")
    print(f"Acceptées : {accepted}")
    print(f"Rejetées : {rejected}")

    return accepted, rejected


known_accepted, known_rejected = report_results(
    test_known, "PATIENTS CONNUS"
)

unknown_accepted, unknown_rejected = report_results(
    test_unknown, "PATIENTS INCONNUS"
)

correct_known = sum(
    item["score"] >= threshold
    and item["candidate_id"] == item["expected_id"]
    for item in test_known
)

print(f"\nConnus correctement identifiés : {correct_known}")
print(f"Inconnus faussement acceptés : {unknown_accepted}")

if test_unknown:
    print(
        "Taux de fausse identification des inconnus : "
        f"{unknown_accepted / len(test_unknown):.2%}"
    )

if test_known:
    print(
        "Taux de non-identification des connus : "
        f"{(len(test_known) - correct_known) / len(test_known):.2%}"
    )


# 6. Export CSV
all_results = (
    valid_known + valid_unknown + test_known + test_unknown
)

output_path = results_dir / "unknown_results.csv"

with output_path.open(
    "w", newline="", encoding="utf-8"
) as output:
    writer = csv.DictWriter(
        output,
        fieldnames=[
            "group", "image", "expected_id",
            "candidate_id", "score", "is_known",
            "decision"
        ]
    )

    writer.writeheader()

    for item in all_results:
        writer.writerow({
            **item,
            "decision": (
                "candidate"
                if item["score"] >= threshold
                else "inconclusive"
            )
        })


all_errors = errors_a + errors_b + errors_c + errors_d

errors_path = results_dir / "unknown_errors.csv"

with errors_path.open(
    "w", newline="", encoding="utf-8"
) as output:
    writer = csv.DictWriter(
        output,
        fieldnames=["group", "image", "error"]
    )
    writer.writeheader()
    writer.writerows(all_errors)

print(f"\nÉchecs techniques : {len(all_errors)}")
print(f"Résultats enregistrés : {output_path}")
print(f"Erreurs enregistrées : {errors_path}")
