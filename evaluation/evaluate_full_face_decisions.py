"""Evaluation 1:N visage avec le seuil ET la marge réels du moteur E3.

Depuis la racine BioMedID :
    python -m evaluation.evaluate_full_face_decisions
"""

import csv
from pathlib import Path

from backend.app.biometrics.face import (
    ENGINE_VERSION,
    TEMPLATE_FORMAT,
    FaceEngine,
    FaceError,
    search_gallery,
)
from backend.app.biometrics.face_decision import decide_face

DATA_DIR = Path("data_local")
RESULTS_DIR = Path("evaluation/results")
THRESHOLD = 0.6102
AMBIGUITY_MARGIN = 0.05


def evaluate_one(engine, gallery, image_path, expected_id, group):
    query = engine.extract_template(image_path.read_bytes(), "image/png")
    ranking = search_gallery(query.template_bytes, gallery)
    decision = decide_face(ranking, THRESHOLD, AMBIGUITY_MARGIN)

    return {
        "group": group,
        "image": str(image_path),
        "expected_id": expected_id or "",
        "best_candidate_id": ranking[0].patient_id if ranking else "",
        "best_score": decision.face_score,
        "second_score": decision.second_score,
        "margin": decision.margin,
        "decision": decision.decision,
        "candidate_id": decision.candidate_id or "",
        "reason_code": decision.reason_code or "",
    }


def calculate_metrics(records):
    known = [item for item in records if item["group"] == "test_known"]
    unknown = [item for item in records if item["group"] == "test_unknown"]
    if not known or not unknown:
        raise ValueError("Au moins une recherche connue et une inconnue sont nécessaires")

    correct_known = sum(
        item["decision"] == "candidate"
        and item["candidate_id"] == item["expected_id"]
        for item in known
    )
    false_known_identity = sum(
        item["decision"] == "candidate"
        and item["candidate_id"] != item["expected_id"]
        for item in known
    )
    rejected_known = sum(item["decision"] == "inconclusive" for item in known)
    accepted_unknown = sum(item["decision"] == "candidate" for item in unknown)
    rank1_correct = sum(
        item["best_candidate_id"] == item["expected_id"]
        for item in known
    )
    ambiguous = sum(item["reason_code"] == "AMBIGUOUS_MATCH" for item in records)

    return {
        "known_count": len(known),
        "unknown_count": len(unknown),
        "correct_known": correct_known,
        "false_known_identity": false_known_identity,
        "rejected_known": rejected_known,
        "accepted_unknown": accepted_unknown,
        "rank1": rank1_correct / len(known),
        "fpir": accepted_unknown / len(unknown),
        "fnir": (len(known) - correct_known) / len(known),
        "ambiguous_count": ambiguous,
    }


def save_csv(file_path, fieldnames, records):
    with file_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


def main():
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    subject_dirs = sorted(
        item for item in DATA_DIR.glob("subject_*") if item.is_dir()
    )
    if len(subject_dirs) != 5:
        raise ValueError(f"Galerie attendue : 5 sujets, trouvé : {len(subject_dirs)}")

    unknown_images = sorted((DATA_DIR / "yale_unknown/test").rglob("*.png"))
    if not unknown_images:
        raise FileNotFoundError("Images de test inconnues introuvables")

    engine = FaceEngine(device="cpu")
    gallery = []
    for subject_dir in subject_dirs:
        reference_path = subject_dir / "InNormal.png"
        reference = engine.extract_template(reference_path.read_bytes(), "image/png")
        gallery.append({
            "patient_id": subject_dir.name,
            "template_bytes": reference.template_bytes,
            "template_format": TEMPLATE_FORMAT,
            "engine_version": ENGINE_VERSION,
            "status": "active",
        })

    items = [
        (subject_dir / "OutE.png", subject_dir.name, "test_known")
        for subject_dir in subject_dirs
    ]
    items.extend((image_path, None, "test_unknown") for image_path in unknown_images)

    results = []
    errors = []
    for image_path, expected_id, group in items:
        try:
            results.append(evaluate_one(engine, gallery, image_path, expected_id, group))
        except (FaceError, OSError, ValueError) as error:
            errors.append({
                "group": group,
                "image": str(image_path),
                "error": str(error),
            })

    results_path = RESULTS_DIR / "full_face_decisions.csv"
    errors_path = RESULTS_DIR / "full_face_decision_errors.csv"
    save_csv(
        results_path,
        ["group", "image", "expected_id", "best_candidate_id", "best_score",
         "second_score", "margin", "decision", "candidate_id", "reason_code"],
        results,
    )
    save_csv(errors_path, ["group", "image", "error"], errors)

    print("\n=== DECISION FACIALE COMPLETE : TEST ===")
    print(f"Seuil : {THRESHOLD:.4f} | Marge : {AMBIGUITY_MARGIN:.2f}")
    print(f"Requêtes prévues : {len(items)}")
    print(f"Requêtes exploitées : {len(results)}")
    print(f"Erreurs d'acquisition/extraction : {len(errors)}")

    if errors:
        print("ATTENTION : des requêtes ont échoué techniquement.")
        print("Les métriques ci-dessous portent uniquement sur les requêtes exploitables.")

    try:
        metrics = calculate_metrics(results)
    except ValueError as error:
        print(f"Métriques indisponibles : {error}")
        print(f"Fichiers : {results_path} | {errors_path}")
        return

    for key, value in metrics.items():
        print(f"{key}: {value:.2%}" if key in {"fpir", "fnir", "rank1"}
              else f"{key}: {value}")

    metrics_path = RESULTS_DIR / "full_face_decision_metrics.csv"
    save_csv(
        metrics_path,
        ["metric", "value", "threshold", "ambiguity_margin"],
        [{"metric": key, "value": value, "threshold": THRESHOLD,
          "ambiguity_margin": AMBIGUITY_MARGIN} for key, value in metrics.items()],
    )
    print(f"\nFichiers : {results_path}, {errors_path}, {metrics_path}")


if __name__ == "__main__":
    main()
