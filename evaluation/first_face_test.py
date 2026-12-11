
from pathlib import Path

import torch
import torch.nn.functional as F
from PIL import Image
from facenet_pytorch import MTCNN, InceptionResnetV1


# -----------------------------------
# 1. Configuration
# -----------------------------------

dataset_dir = Path("data_local")

device = torch.device(
    "cuda" if torch.cuda.is_available() else "cpu"
)

print(f"Appareil utilisé : {device}")

# Détection et alignement du visage
detector = MTCNN(
    image_size=160,
    margin=0,
    keep_all=False,
    device=device
)

# Modèle de reconnaissance pré-entraîné
recognizer = InceptionResnetV1(
    pretrained="vggface2"
).eval().to(device)


# -----------------------------------
# 2. Extraction de l'embedding
# -----------------------------------

def extract_embedding(image_path):
    image = Image.open(image_path).convert("RGB")

    # Détecter et aligner le visage
    face_tensor = detector(image)

    if face_tensor is None:
        raise ValueError(
            f"Aucun visage détecté : {image_path}"
        )

    # Extraire les caractéristiques faciales
    with torch.inference_mode():
        embedding = recognizer(
            face_tensor.unsqueeze(0).to(device)
        )

        # Normalisation L2
        embedding = F.normalize(
            embedding, dim=1
        )

    return embedding.squeeze(0)


# -----------------------------------
# 3. Enrôlement des personnes
# -----------------------------------

gallery = {}

subject_dirs = sorted(
    dataset_dir.glob("subject_*")
)

for subject_dir in subject_dirs:

    reference_path = subject_dir / "InNormal.png"

    if not reference_path.exists():
        print(f"Image absente : {reference_path}")
        continue

    try:
        embedding = extract_embedding(reference_path)

        gallery[subject_dir.name] = embedding

        print(f"Enrôlement OK : {subject_dir.name}")

    except Exception as error:
        print(
            f"Erreur enrôlement {subject_dir.name}: {error}"
        )

if not gallery:
    raise RuntimeError(
        "Aucun sujet enrôlé. Vérifie le dataset."
    )


# -----------------------------------
# 4. Recherche faciale 1:N
# -----------------------------------

def search_face(image_path, gallery):

    probe_embedding = extract_embedding(image_path)

    scores = {}

    for subject_id, reference_embedding in gallery.items():

        similarity = F.cosine_similarity(
            probe_embedding.unsqueeze(0),
            reference_embedding.unsqueeze(0)
        ).item()

        scores[subject_id] = similarity

    if not scores:
        raise ValueError("Galerie vide")

    best_match = max(
        scores, key=scores.get
    )

    return best_match, scores


# -----------------------------------
# 5. Test avec les yeux fermés
# -----------------------------------

correct_count = 0
tested_count = 0
failed_count = 0

print("\n--- TEST YEUX FERMÉS ---")

for subject_dir in subject_dirs:

    test_path = subject_dir / "InE.png"

    if subject_dir.name not in gallery:
        continue

    if not test_path.exists():
        print(f"Image absente : {test_path}")
        failed_count += 1
        continue

    try:
        predicted_id, scores = search_face(
            test_path, gallery
        )

        expected_id = subject_dir.name

        best_score = scores[predicted_id]

        correct = predicted_id == expected_id

        tested_count += 1

        if correct:
            correct_count += 1

        print(f"\nPatient réel : {expected_id}")
        print(f"Candidat classé 1er : {predicted_id}")
        print(f"Score cosinus : {best_score:.4f}")
        print(f"Classement correct : {correct}")

        print("Scores par candidat :")
        for subject_id, score in sorted(
            scores.items(),
            key=lambda item: item[1],
            reverse=True
        ):
            print(f"  {subject_id}: {score:.4f}")

    except Exception as error:
        failed_count += 1
        print(
            f"Erreur test {subject_dir.name}: {error}"
        )


# -----------------------------------
# 6. Résultats
# -----------------------------------

print("\n--- RÉSULTATS FINAUX ---")

print(f"Personnes enrôlées : {len(gallery)}")
print(f"Tests exécutés : {tested_count}")
print(f"Tests échoués : {failed_count}")
print(f"Classements corrects : {correct_count}")

if tested_count > 0:
    rank1 = correct_count / tested_count * 100

    print(f"Rang-1 préliminaire : {rank1:.2f}%")

print(
    "Attention : classement sans seuil de rejet."
)
