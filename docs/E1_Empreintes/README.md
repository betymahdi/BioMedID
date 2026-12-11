# Pour E1 — Ce qu'il te faut d'E3 pour développer les empreintes

## Tu peux commencer immédiatement

Ton moteur doit traiter les empreintes et produire **un score brut par patient de la galerie**, pas uniquement le meilleur patient. E3 s'occupe de la fusion.

### Interface commune déjà préparée par E3

Deux fichiers réutilisables sont joints dans `fichiers_python/` :
- `contracts.py` : classe `ModalityScores` et validation de la compatibilité avec les scores faciaux.
- `calibration.py` : classe `CalibrationProfile` et normalisation des scores.

Dans le dépôt principal, leur emplacement est `backend/app/fusion/`. Ces copies sont des références de contrat : **ne pas les dupliquer dans des modules divergents** si vous travaillez sur le même dépôt.

```python
from backend.app.fusion.contracts import ModalityScores

fingerprint_batch = ModalityScores(
    case_id="CASE_001", gallery_id="GALLERY_001",
    modality="fingerprint", engine_name="MOTEUR_E1",
    engine_version="1.0", score_type="SCORE_BRUT_E1",
    higher_is_better=True,
    scores={"PAT_001": 0.82, "PAT_002": 0.21},
)
fingerprint_batch.validate()
```

**Les valeurs 0.82/0.21 sont fictives.** Si une distance faible est meilleure, `higher_is_better=False`. Documenter l'unité et le sens des scores ; ne pas les présenter comme probabilités.

## À coordonner avec E3 dès le départ

- Même ensemble de `patient_id`, même `case_id` et même `gallery_id` que le lot facial.
- Données réellement appariées visage/empreinte, avec droit d'usage ; annoncer rapidement si le dataset choisi ne permet pas cet appariement.
- Un jeu d'enrôlement, un jeu de validation et un jeu de test distincts selon un protocole reproductible.
- Le profil de calibration du doigt et le réglage des seuils doivent provenir de la validation.

## Ce que tu dois remettre à E3

1. Le code d'extraction/comparaison et son point d'entrée Python.
2. Un lot `ModalityScores` valide sur chaque requête et ses identifiants appariés.
3. Les scores bruts de validation et de test, pour tous les patients de la galerie.
4. La description du moteur, de sa version, de son `score_type` et de son orientation.
5. La calibration et les résultats du mode empreinte seule.

**Blocage actuel** : sans vraies empreintes appariées, E3 ne peut pas calibrer ni mesurer l'apport de la fusion. Les seuils et poids multimodaux existants sont provisoires.
