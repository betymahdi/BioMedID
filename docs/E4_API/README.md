# Pour E4 — Ce qu'il te faut d'E3 pour développer FastAPI et le stockage

## Entrées/sorties du moteur E3

Ces fonctions existent dans le code E3 actuel ; **récupérer le dépôt E3 à jour**, non fourni dans ce dossier de documentation :

```python
from backend.app.biometrics.face import FaceEngine, search_gallery, FaceError
from backend.app.biometrics.face_adapter import build_face_scores_contract
from backend.app.fusion.service import run_biometric_service
from backend.app.fusion.api_response import build_api_response
```

Chemin de traitement après contrôle d'autorisation E2 :

```python
engine = FaceEngine()
query = engine.extract_template(image_bytes, mime_type)
ranking = search_gallery(query.template_bytes, active_references)
face_batch = build_face_scores_contract(case_id, gallery_id, ranking)
result = run_biometric_service(
    case_id=case_id, gallery_id=gallery_id, face_batch=face_batch,
)
response = build_api_response(result, authorization_id=authorization_id)
```

**Snippet de liaison, non route FastAPI exécutable**. Les variables sont construites par E4 et les références sont déchiffrées sous contrôle E2. Pour le multimodal, E4 devra aussi fournir le lot de scores E1 et des paramètres réellement validés. Ne pas activer `allow_experimental_parameters=True` dans le parcours présenté comme validé.

## Format de référence faciale à fournir à E3

```python
active_references = [{
    "patient_id": "PAT_001",
    "status": "active",
    "template_bytes": b"...",  # placeholder, PAS un gabarit valide
    "template_format": "float32-l2-512-v1",
    "engine_version": "2.6.0",
}]
```

Le système doit conserver les métadonnées nécessaires et transmettre uniquement les références actives de la galerie pertinente. E3 valide les formats et identifiants, mais **E4/E2 doivent vérifier les droits d'accès**.

## Champs de la réponse `build_api_response`

`schema_version`, `case_id`, `authorization_id`, `gallery_id`, `mode`, `internal_mode`, `used_modalities`, `decision`, `candidate_id`, `identity_status`, `score`, `face_score`, `fingerprint_score`, `fusion_score`, `score_type`, `reason_code`.

- `decision`: `candidate` ou `inconclusive`.
- `identity_status`: **toujours `unconfirmed`** ; jamais ouvrir un dossier médical sur la seule base du candidat.
- Pas de gabarit ni photo renvoyés au frontend.
- `score` varie selon le mode ; ne pas l'assimiler à une probabilité d'identité.
- `internal_mode=none` peut être représenté par `mode=degraded`, mais `used_modalities=[]` : gérer ce cas dans l'UI.

## Ce que tu dois implémenter

1. API de capture et d'enrôlement, après authentification/autorisation E2.
2. Base de données de patients pseudonymisés, statut des gabarits et stockage de **chiffrés**, pas de vecteurs en clair.
3. Enchaînement : contrôle d'autorisation → références autorisées → extraction E3 → comparaison → fusion E3/E1 → réponse minimale.
4. Gestion des erreurs `FaceError`, galerie vide, `inconclusive`, modalité absente, incohérence d'identifiants et paramètres de fusion non validés.
5. Affichage du candidat **non confirmé**, sans accès médical automatique.
6. Logs d'audit selon le contrat E2, sans photo ni gabarit.

## Ce que tu dois retourner à E3

- Route/contrat FastAPI et schémas requête/réponse.
- Schéma de stockage (`patient_id`, `gallery_id`, statut, version, gabarit chiffré).
- Tests d'intégration E3 + E2 : connu, inconnu, image invalide, galerie vide, révocation, absence d'autorisation.
