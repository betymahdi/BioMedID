# Pour E2 — Ce qu'il te faut d'E3 pour développer la sécurité

## Les données biométriques que produit E3

- Entrée extraction : `image_bytes` et `mime_type` (photo temporaire).
- Sortie extraction : `FaceTemplate.template_bytes`, soit **512 nombres float32 normalisés L2** = **2048 octets** ; format `float32-l2-512-v1`, moteur FaceNet via `facenet-pytorch 2.6.0`.
- Métadonnées : `patient_id`, `status`, `engine_version`, `template_format` et métadonnées de qualité.
- Sortie recherche : scores/décision, pas les 2048 octets envoyés au navigateur.

**À ne pas faire** : traiter les embeddings comme des données anonymes ou les utiliser comme des mots de passe/hash irréversibles. Pour le cosinus E3 a besoin des valeurs numériques originales en mémoire lors de la comparaison.

## Interfaces à concevoir avec E4 (NON implémentées chez E3)

1. Chiffrer les gabarits **au repos** (par exemple AES-GCM) et protéger les clés hors de la base et du dépôt.
2. Autoriser le déchiffrement uniquement dans le parcours d'une recherche autorisée.
3. Définir authentification, MFA si requis, RBAC et vérification de l'autorisation médicale préalable.
4. Définir traçabilité : acteur, `case_id`, `authorization_id`, action, résultat, horodatage ; **jamais photo, embedding ou clé dans les logs**.
5. Définir `active` / `suspended` / `revoked`, suppression des données et traitement des sauvegardes.
6. Définir la protection TLS des communications avec E4.

## Séquence cible

Enrôlement : E3 extrait → E2 protège le gabarit → E4 stocke le chiffré.

Recherche : E2/E4 vérifient l'autorisation → récupèrent et déchiffrent en zone autorisée → E3 compare temporairement les gabarits lisibles → E4 n'expose que le résultat autorisé.

E3 filtre déjà `status=active`, **mais cela n'authentifie pas l'utilisateur**.

## Ce que tu dois remettre à E3/E4

1. Le contrat de chiffrement/déchiffrement et les métadonnées nécessaires (nonce, version de clé, intégrité, éventuellement AAD).
2. Les règles concrètes : qui peut enrôler/rechercher/consulter, et vérification avant appel E3.
3. Les événements d'audit et leur format.
4. Les règles de conservation, révocation et suppression.
5. Des tests qui prouvent qu'un accès non autorisé ne peut pas atteindre le moteur biométrique via l'API.

Les noms d'API de sécurité seront définis par E2/E4 ; **E3 n'a pas de fonction AES-GCM à fournir**.
