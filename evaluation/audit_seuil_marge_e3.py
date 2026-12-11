"""Audit reproductible des seuils BioMed-ID, sans modifier le modèle.

À placer dans evaluation/audit_seuil_marge_e3.py.
Depuis la racine BioMedID : python -m evaluation.audit_seuil_marge_e3
"""
import csv
from pathlib import Path

RESULTS_DIR = Path('evaluation/results')
UNKNOWN_RESULTS = RESULTS_DIR / 'unknown_results.csv'
FULL_DECISIONS = RESULTS_DIR / 'full_face_decisions.csv'
FACE_RESULTS = RESULTS_DIR / 'face_results.csv'
SIMILARITY_THRESHOLD = 0.6102
AMBIGUITY_MARGIN = 0.05


def load_csv(file_path):
    with file_path.open('r', newline='', encoding='utf-8-sig') as source:
        return list(csv.DictReader(source))


def percentage(count, total):
    return f'{100 * count / total:.2f}%' if total else 'non calculable'


rows = load_csv(UNKNOWN_RESULTS)
known_validation = [float(item['score']) for item in rows if item['group'] == 'validation_known']
unknown_validation = [float(item['score']) for item in rows if item['group'] == 'validation_unknown']

if not known_validation or not unknown_validation:
    raise RuntimeError('Groupes de validation incomplets')

candidate_scores = sorted(set(known_validation + unknown_validation))
thresholds = [candidate_scores[0] - 0.001]
thresholds.extend((first + second) / 2 for first, second in zip(candidate_scores, candidate_scores[1:]))
thresholds.append(candidate_scores[-1] + 0.001)


def balanced_accuracy(threshold):
    accepted_known = sum(score >= threshold for score in known_validation) / len(known_validation)
    rejected_unknown = sum(score < threshold for score in unknown_validation) / len(unknown_validation)
    return (accepted_known + rejected_unknown) / 2


selected_threshold = max(thresholds, key=lambda threshold: (balanced_accuracy(threshold), threshold))

print('=== VALIDATION DU SEUIL ===')
print(f'Connus : {len(known_validation)} ; inconnus : {len(unknown_validation)}')
print(f'Minimum connu : {min(known_validation):.6f}')
print(f'Maximum inconnu : {max(unknown_validation):.6f}')
print(f'Seuil calculé : {selected_threshold:.8f}')
print(f'Seuil utilisé : {SIMILARITY_THRESHOLD:.4f}')
print(f'Balanced accuracy validation : {percentage(round(balanced_accuracy(selected_threshold) * 1000000),1000000)}')
print(f'Seuil cohérent à 4 décimales : {round(selected_threshold,4) == SIMILARITY_THRESHOLD}')

full_rows = load_csv(FULL_DECISIONS)
print('\n=== DÉCISIONS DU TEST OUVERT ===')
for group_name in ('test_known', 'test_unknown'):
    group_rows = [item for item in full_rows if item['group'] == group_name]
    if not group_rows:
        raise RuntimeError(f'Groupe absent : {group_name}')
    accepted = sum(item['decision'] == 'candidate' for item in group_rows)
    low_margin = sum(float(item['margin']) < AMBIGUITY_MARGIN for item in group_rows)
    low_margin_above_threshold = sum(
        float(item['margin']) < AMBIGUITY_MARGIN
        and float(item['best_score']) >= SIMILARITY_THRESHOLD
        for item in group_rows
    )
    print(f'{group_name}: n={len(group_rows)}, candidate={accepted}, marge < 0.05={low_margin}, marge faible ET score >= seuil={low_margin_above_threshold}')

face_rows = load_csv(FACE_RESULTS)
under_threshold = [item for item in face_rows if float(item['best_score']) < SIMILARITY_THRESHOLD]
low_margin = [item for item in face_rows if float(item['margin']) < AMBIGUITY_MARGIN]
print('\n=== ROBUSTESSE EXPLORATOIRE ===')
print(f'Images : {len(face_rows)}')
print(f'Scores sous le seuil : {len(under_threshold)}')
print(f'Marges sous 0.05 : {len(low_margin)}')
print('Note : ne pas utiliser ces résultats pour modifier le seuil figé sur validation.')
