"""Audit reproductible du detecteur MTCNN utilise dans BioMed-ID.

Execution depuis la racine BioMedID :
    python -m evaluation.audit_mtcnn_detection

N'effectue pas d'identification FaceNet. Ne modifie pas les images.
"""
import csv
import math
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from facenet_pytorch import MTCNN


DATA_DIR = Path('data_local')
OUTPUT_DIR = Path('evaluation/results')
DETECTION_THRESHOLD = 0.90


def capture_condition(filename):
    stem = Path(filename).stem
    if stem == 'InNormal':
        return 'enrollment'
    if stem.endswith('Down') or stem.endswith('Up'):
        return 'vertical_pose'
    if stem.endswith('Dim'):
        return 'dim_light'
    if stem.endswith('E'):
        return 'eyes_closed'
    if stem.endswith('Light'):
        return 'bright_light'
    if 'Glasses' in stem:
        return 'glasses'
    if 'Left' in stem or 'Right' in stem:
        return 'side_pose'
    return 'other'


def audit_image(detector, image_path):
    with Image.open(image_path) as source:
        image = ImageOps.exif_transpose(source).convert('RGB')

    boxes, confidences = detector.detect(image)
    detection_count = 0 if boxes is None else len(boxes)
    confidence = None
    outcome = 'NO_FACE'

    if detection_count > 1:
        outcome = 'MULTIPLE_FACES'
    elif detection_count == 1:
        confidence = float(confidences[0])
        if not math.isfinite(confidence):
            outcome = 'INVALID_CONFIDENCE'
        elif confidence < DETECTION_THRESHOLD:
            outcome = 'LOW_DETECTION_CONFIDENCE'
        else:
            outcome = 'PASS'

    return {
        'subject_id': image_path.parent.name,
        'filename': image_path.name,
        'condition': capture_condition(image_path.name),
        'is_enrollment': image_path.name == 'InNormal.png',
        'image_width': image.width,
        'image_height': image.height,
        'detection_count': detection_count,
        'confidence': confidence,
        'outcome': outcome,
    }


def write_csv(file_path, rows, fieldnames):
    with file_path.open('w', newline='', encoding='utf-8') as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    image_paths = sorted(DATA_DIR.glob('subject_*/*.png'))
    if not image_paths:
        raise SystemExit('Aucune image trouvee dans data_local/subject_*/*.png')

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    detector = MTCNN(
        image_size=160,
        margin=0,
        keep_all=False,
        device='cpu',
    )

    results = []
    for index, image_path in enumerate(image_paths, start=1):
        try:
            item = audit_image(detector, image_path)
        except (UnidentifiedImageError, OSError, ValueError) as error:
            item = {
                'subject_id': image_path.parent.name,
                'filename': image_path.name,
                'condition': capture_condition(image_path.name),
                'is_enrollment': image_path.name == 'InNormal.png',
                'image_width': None,
                'image_height': None,
                'detection_count': None,
                'confidence': None,
                'outcome': 'INVALID_IMAGE',
            }
            print(f'Erreur de lecture : {image_path} : {error}')
        results.append(item)
        if index % 25 == 0 or index == len(image_paths):
            print(f'Images analysees : {index}/{len(image_paths)}')

    write_csv(
        OUTPUT_DIR / 'mtcnn_detection_details.csv',
        results,
        ['subject_id', 'filename', 'condition', 'is_enrollment',
         'image_width', 'image_height', 'detection_count', 'confidence', 'outcome'],
    )

    groups = defaultdict(list)
    for item in results:
        groups[item['condition']].append(item)

    summary = []
    for condition, group in sorted(groups.items()):
        passed = sum(item['outcome'] == 'PASS' for item in group)
        valid_confidences = [item['confidence'] for item in group if item['confidence'] is not None and math.isfinite(item['confidence'])]
        summary.append({
            'condition': condition,
            'images': len(group),
            'passed': passed,
            'pass_rate_pct': round(100 * passed / len(group), 2),
            'min_confidence': round(min(valid_confidences), 6) if valid_confidences else None,
            'mean_confidence': round(sum(valid_confidences) / len(valid_confidences), 6) if valid_confidences else None,
            'rejected': len(group) - passed,
        })

    write_csv(
        OUTPUT_DIR / 'mtcnn_detection_by_condition.csv',
        summary,
        ['condition', 'images', 'passed', 'pass_rate_pct', 'min_confidence', 'mean_confidence', 'rejected'],
    )

    passed_total = sum(item['outcome'] == 'PASS' for item in results)
    print('\n=== AUDIT MTCNN ===')
    print(f'Images analysees : {len(results)}')
    print(f'Seuil de confiance : {DETECTION_THRESHOLD}')
    print(f'Images acceptables pour extraction : {passed_total}/{len(results)}')
    for condition, count in sorted(groups.items()):
        passed = sum(item['outcome'] == 'PASS' for item in count)
        print(f'{condition}: {passed}/{len(count)} acceptables')
    for outcome in sorted({item['outcome'] for item in results}):
        print(f'{outcome}: {sum(item["outcome"] == outcome for item in results)}')
    print('Fichiers : evaluation/results/mtcnn_detection_details.csv et mtcnn_detection_by_condition.csv')
    print('Note : confiance MTCNN != probabilite de reconnaissance correcte.')


if __name__ == '__main__':
    main()
