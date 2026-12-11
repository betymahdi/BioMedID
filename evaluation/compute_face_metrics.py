
import csv
from pathlib import Path


RESULTS_DIR = Path("evaluation/results")
THRESHOLD = 0.6102

FACE_CSV = RESULTS_DIR / "face_results.csv"
UNKNOWN_CSV = RESULTS_DIR / "unknown_results.csv"
METRICS_CSV = RESULTS_DIR / "face_metrics.csv"


def read_csv(file_path):
    if not file_path.is_file():
        raise FileNotFoundError(file_path)

    with file_path.open(
        "r",
        encoding="utf-8-sig",
        newline=""
    ) as source:
        return list(csv.DictReader(source))


# 1. Charger les résultats existants
face_rows = read_csv(FACE_CSV)
all_rows = read_csv(UNKNOWN_CSV)

known_test = [
    item for item in all_rows
    if item["group"] == "test_known"
]

unknown_test = [
    item for item in all_rows
    if item["group"] == "test_unknown"
]

if not face_rows or not known_test or not unknown_test:
    raise ValueError("Ensemble de test incomplet")


# 2. Rang-1 sur les 140 recherches connues
closed_set_correct = sum(
    item["predicted_id"] == item["subject_id"]
    for item in face_rows
)

rank1_closed = closed_set_correct / len(face_rows)


# 3. Recherche ouverte : connus et inconnus
def accepted(item):
    return float(item["score"]) >= THRESHOLD


correct_known = sum(
    accepted(item)
    and item["candidate_id"] == item["expected_id"]
    for item in known_test
)

incorrect_known = len(known_test) - correct_known

false_identifications = sum(
    accepted(item)
    for item in unknown_test
)

correct_unknown = (
    len(unknown_test) - false_identifications
)

# Taux d'erreur sur les recherches 1:N
fnir = incorrect_known / len(known_test)
fpir = false_identifications / len(unknown_test)

# Rang-1 sans tenir compte du seuil
rank1_test = sum(
    item["candidate_id"] == item["expected_id"]
    for item in known_test
) / len(known_test)


# 4. Afficher les résultats
print("\n========== EVALUATION FACIALE ==========")

print("\n--- RECHERCHE FERMEE ---")
print(f"Recherches connues : {len(face_rows)}")
print(f"Classements corrects : {closed_set_correct}")
print(f"Rang-1 : {rank1_closed:.2%}")

print("\n--- RECHERCHE OUVERTE ---")
print(f"Seuil fixe : {THRESHOLD:.4f}")
print(f"Connus testés : {len(known_test)}")
print(f"Inconnus testés : {len(unknown_test)}")

print(f"Rang-1 des connus : {rank1_test:.2%}")
print(f"Connus bien identifiés : {correct_known}")
print(f"Connus non identifiés : {incorrect_known}")

print(f"Inconnus rejetés : {correct_unknown}")
print(f"Inconnus acceptés à tort : {false_identifications}")

print(f"FPIR observé : {fpir:.2%}")
print(f"FNIR observé : {fnir:.2%}")


# 5. Enregistrer les métriques
metrics = [
    ("rank1_closed", rank1_closed, len(face_rows)),
    ("rank1_test", rank1_test, len(known_test)),
    ("fpir", fpir, len(unknown_test)),
    ("fnir", fnir, len(known_test)),
]

with METRICS_CSV.open(
    "w",
    newline="",
    encoding="utf-8"
) as output:

    writer = csv.writer(output)

    writer.writerow([
        "metric",
        "value",
        "sample_count",
        "threshold",
    ])

    for metric_name, value, sample_count in metrics:
        writer.writerow([
            metric_name,
            value,
            sample_count,
            THRESHOLD,
        ])


print(f"\nRésultats enregistrés : {METRICS_CSV}")
