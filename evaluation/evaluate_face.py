
from pathlib import Path
import csv

import torch
import torch.nn.functional as F
from PIL import Image
from facenet_pytorch import MTCNN, InceptionResnetV1


# ======================================
# 1. CONFIGURATION
# ======================================

dataset_dir = Path("data_local")
results_dir = Path("evaluation/results")
results_dir.mkdir(parents=True, exist_ok=True)

device = torch.device(
    "cuda" if torch.cuda.is_available() else "cpu"
)

print(f"Appareil utilisé : {device}")

detector = MTCNN(
    image_size=160,
    margin=0,
    keep_all=False,
    device=device
)

recognizer = InceptionResnetV1(
    pretrained="vggface2"
).eval().to(device)


# ======================================
# 2. EXTRACTION DES EMBEDDINGS
# ======================================

def extract_embedding(image_path):
    with Image.open(image_path) as source:
        image = source.convert("RGB")

    face_tensor = detector(image)

    if face_tensor is None:
        raise ValueError("NO_FACE")

    with torch.inference_mode():
        embedding = recognizer(
            face_tensor.unsqueeze(0).to(device)
        )

        embedding = F.normalize(
            embedding, dim=1
        )

    return embedding.squeeze(0)


# ======================================
# 3. ENRÔLEMENT
# ======================================

gallery = {}
subject_dirs = sorted(dataset_dir.glob("subject_*"))

for subject_dir in subject_dirs:
    reference_path = subject_dir / "InNormal.png"

    if not reference_path.is_file():
        print(f"Référence absente : {reference_path}")
        continue

    try:
        gallery[subject_dir.name] = extract_embedding(
            reference_path
        )
        print(f"Enrôlement OK : {subject_dir.name}")

    except Exception as error:
        print(f"Échec enrôlement : {error}")


if not gallery:
    raise RuntimeError("Aucun sujet enrôlé")


# ======================================
# 4. RECHERCHE 1:N
# ======================================

def search_face(image_path, gallery):
    probe_embedding = extract_embedding(image_path)

    scores = {}

    for subject_id, reference_embedding in gallery.items():
        similarity = F.cosine_similarity(
            probe_embedding.unsqueeze(0),
            reference_embedding.unsqueeze(0)
        ).item()

        scores[subject_id] = similarity

    ranking = sorted(
        scores.items(),
        key=lambda item: item[1],
        reverse=True
    )

    return ranking


# ======================================
# 5. ÉVALUATION DE TOUTES LES IMAGES
# ======================================

results = []
failed_images = []

for subject_dir in subject_dirs:
    expected_id = subject_dir.name

    if expected_id not in gallery:
        continue

    for image_path in sorted(subject_dir.glob("*.png")):

        # Ne pas tester l'image d'enrôlement
        if image_path.name == "InNormal.png":
            continue

        try:
            ranking = search_face(
                image_path, gallery
            )

            predicted_id, best_score = ranking[0]

            second_score = (
                ranking[1][1]
                if len(ranking) > 1
                else None
            )

            correct = predicted_id == expected_id

            margin = (
                best_score - second_score
                if second_score is not None
                else None
            )

            results.append({
                "subject_id": expected_id,
                "image": image_path.name,
                "predicted_id": predicted_id,
                "best_score": round(best_score, 4),
                "second_score": (
                    round(second_score, 4)
                    if second_score is not None
                    else None
                ),
                "margin": (
                    round(margin, 4)
                    if margin is not None
                    else None
                ),
                "correct": correct
            })

            status = "OK" if correct else "ERREUR"

            print(
                f"{expected_id} | {image_path.name} | "
                f"{predicted_id} | {best_score:.4f} | "
                f"{status}"
            )

        except Exception as error:
            failed_images.append({
                "subject_id": expected_id,
                "image": image_path.name,
                "error": str(error)
            })

            print(f"ÉCHEC : {image_path.name} : {error}")


# ======================================
# 6. SAUVEGARDE CSV
# ======================================

results_path = results_dir / "face_results.csv"

with open(
    results_path,
    "w",
    newline="",
    encoding="utf-8"
) as output:
    writer = csv.DictWriter(
        output,
        fieldnames=[
            "subject_id",
            "image",
            "predicted_id",
            "best_score",
            "second_score",
            "margin",
            "correct"
        ]
    )

    writer.writeheader()
    writer.writerows(results)


errors_path = results_dir / "face_errors.csv"

with open(
    errors_path,
    "w",
    newline="",
    encoding="utf-8"
) as output:
    writer = csv.DictWriter(
        output,
        fieldnames=["subject_id", "image", "error"]
    )

    writer.writeheader()
    writer.writerows(failed_images)


# ======================================
# 7. STATISTIQUES
# ======================================

total = len(results)
correct_count = sum(
    1 for result in results if result["correct"]
)

print("\n========== BILAN ==========")

print(f"Personnes enrôlées : {len(gallery)}")
print(f"Tests exécutés : {total}")
print(f"Échecs techniques : {len(failed_images)}")
print(f"Classements corrects : {correct_count}")

if total:
    accuracy = correct_count / total * 100
    print(f"Rang-1 préliminaire : {accuracy:.2f}%")

print(f"\nRésultats : {results_path}")
print(f"Erreurs : {errors_path}")

print(
    "\nATTENTION : évaluation préliminaire "
    "sans seuil de rejet ni sujets inconnus."
)
