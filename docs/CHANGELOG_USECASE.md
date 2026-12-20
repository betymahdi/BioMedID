# CHANGELOG — Portage vers le cas d'usage « un seul hôpital, 1:N, BioHash »

Branche : `feat/usecase-1hopital` (depuis `feat/security`), puis **`feat/usecase-final`**.
Règle : chaque modification est listée ici avec **raison**, **fichier** et **test associé**.
Les modules E2 (`backend/app/security`) et E3 (`fusion`, `biometrics`) ne sont pas
modifiés en silence ; les tests existants restent verts (ou sont adaptés et justifiés).

## Corrections de champs et d'enrôlement (`feat/ux-interface`)

Deux correctifs, un commit chacun ; aucune règle de sécurité abaissée ; ni clés,
ni `.env`, ni bases locales touchées.

| Bug | Cause réelle | Correctif | Fichiers | Test |
|---|---|---|---|---|
| 1 · Champs | « Motif de l'agent » (doc_opening) et « Agent » (doc_agent) étaient des `<input readonly>` : on tapait dedans sans effet. | Remplacés par un **affichage en bloc non éditable** (`.readout`). « Précisions du médecin » (doc_reason) reste éditable. Confirmé que `em_reason` est isolé du formulaire `#search` que le sondage réinitialise : le sondage 3 s n'efface/désactive/redessine jamais la saisie. | `frontend/{index.html,app.js,style.css}` | `frontend/tests/test_fields.py` (statique) + étape navigateur dans `test_workflow.py` |
| 2 · Enrôlement | `/captures/check` et `/enrollments` dupliquaient une validation MIME fragile (`Image.MIME.get(format) != content_type`, dépendante du registre PIL et des libellés navigateur) → « Échec / Format invalide » sur des images valides. De plus, le chargement **paresseux de FaceNet** n'était pas protégé : deux requêtes concurrentes (contrôle + enrôlement) pouvaient le construire deux fois, l'une échouant pendant que l'autre réussissait. | **Validation unifiée** : une seule fonction `_bounded_image` (taille + dimensions) partagée par les deux routes ; le format/MIME est validé par l'**extracteur** (source unique de vérité) → les deux routes s'accordent toujours. Chargement FaceNet **protégé par verrou** (une seule construction). Frontend : message **précis** du serveur affiché, gestion du 422 `{detail:[…]}`, « Opération refusée » en dernier recours ; les vérifications de capture périmées sont annulées (compteur de génération) → **aucune « Échec » résiduelle** après un enrôlement réussi. | `backend/app/api/{main.py,extractors.py}`, `frontend/app.js` | `backend/tests/app/test_ux_interface.py` (check ⇔ enrôlement cohérents, image TIFF réduite réelle, message exploitable) |

## UX interface (`feat/ux-interface`, depuis `feat/ux-autorisation`)

**Objectif : flux de dossier plus sûr et lisible, suppression de l'identité
temporaire manuelle, textes simples, design propre, retour qualité par image.**
Aucune règle de sécurité abaissée ; un commit par étape ; ni clés, ni `.env`, ni
bases locales, ni chiffres d'évaluation touchés.

| Étape | Apport | Fichiers | Tests |
|---|---|---|---|
| A · Flux dossier | Identifiant **généré par le serveur** (jamais saisi par l'agent, renvoyé en lecture seule). **Motif d'ouverture** de l'agent obligatoire (API non vide) ; le médecin le voit dans « À autoriser » et peut ajouter des **précisions séparées** (facultatives) qui **n'écrasent jamais** le motif de l'agent (motif stocké sur le dossier `opening_reason` ; précisions → justification de l'autorisation, sinon repli sur le motif). Migration app sans perte. | `db/models.py`, `db/base.py`, `emergency/service.py`, `security/router.py`, `api/main.py`, `frontend/{index.html,app.js}` | `test_ux_interface.py` (identifiant auto, motif+précisions conservés, repli) ; tests existants adaptés |
| B · Sans biométrie | Retrait de l'**identité temporaire manuelle** (formulaire, route `/temporary-identity`, service `set_manual_identity`, test). Remplacée par un bouton unique **« Poursuivre sans biométrie »** (médecin) : ferme la recherche (`status=closed`), audit `care_without_biometrics`, aucun résumé. La création **automatique** d'identité temporaire (recherche non concluante) et la table restent ; aucune donnée supprimée. | `security/audit.py`, `emergency/service.py`, `api/main.py`, `frontend/{index.html,app.js}` | `test_ux_interface.py` (fermeture, audit, séparation des rôles) |
| C · Textes | Réécriture des libellés/messages (surtout enrôlement) en français simple et court, une idée par phrase, mentions légales réduites. Identifiants d'éléments inchangés. | `frontend/index.html` | parcours navigateur (`frontend/tests`) |
| D · Design | Un seul fichier CSS : cartes, couleur principale sobre, étapes numérotées, **états succès/erreur/attente/en cours avec couleur + icône**, contraste, responsive, thème sombre auto. | `frontend/style.css` | — |
| E · Capture | Route `POST /captures/check` (agents) : verdict **Capturé/Échec** par image + **raison courte** mappée depuis les codes qualité (aucun visage, flou, empreinte faible, format…), **sans** image, BioHash ni score. Frontend : spinner puis vert/rouge, re-capture possible, à l'enrôlement **et** en urgence. | `api/extractors.py`, `api/main.py`, `frontend/app.js` | `test_ux_interface.py` (succès/échec, réservé aux agents) |
| F · Vérification | Tests ajoutés (ci-dessus) et existants adaptés (`frontend/tests/test_workflow.py` au nouveau flux). | — | `pytest`, `ruff`, `bandit`, `node --check` |

**Note (identité temporaire).** La saisie manuelle d'une identité temporaire
relève désormais de la **procédure habituelle de l'hôpital**, hors prototype.
Aucun chiffre ni résultat inventé.

**Résultats** : `pytest` **381 passés, 3 ignorés** (environnement : visages
externes ×2, Playwright ×1) ; `ruff`/`bandit` **propres** sur le code modifié ;
`frontend/app.js` valide (`node --check`).

## UX d'autorisation (`feat/ux-autorisation`, depuis `feat/usecase-final`)

**Objectif : supprimer le copier-coller du code d'autorisation entre agent et
médecin, et ajouter l'heure d'arrivée. Aucune règle de sécurité existante baissée.**
Un commit par étape ; clés, `.env` et bases locales non touchés.

| Étape | Apport | Fichiers | Tests |
|---|---|---|---|
| 1 · Heure d'arrivée | `arrived_at` ajouté au dossier à l'ouverture (défaut = maintenant, modifiable, **jamais future** — tolérance d'horloge 60 s). **Migration sans perte** (ADD COLUMN nullable idempotent, côté app). Exposée dans le formulaire (`<input type="datetime-local">`). | `db/models.py`, `db/base.py`, `emergency/service.py` (`open_case`), `api/main.py` (`OpenRequest`), `frontend/{index.html,app.js}` | `test_ux_autorisation.py` : défaut, modifiable, future refusée |
| 2 · Demande automatique | À l'ouverture, le serveur crée une **demande `pending`** liée au **dossier + agent + hôpital** (`create_authorization_request`, placeholders `doctor_id`/`medical_reason`, inutilisable tant que non approuvée). **L'identifiant d'autorisation n'est plus jamais renvoyé ni saisi.** Audit `authorization_requested`. | `security/authorizations.py`, `security/audit.py` (nouvelle action), `emergency/service.py` | `test_ux_autorisation.py` : demande pending créée, identifiant jamais exposé ; `test_api_smoke.py` (`authorization_id` absent) |
| 3 · Boîte du médecin | Écran « À autoriser » listant les demandes `pending` de **SON hôpital** (dossier, heure d'arrivée, agent), **sondage 3 s** (pas de WebSocket). Approbation = motif + 2 attestations + **TOTP frais** → `active` (`approve_authorization_request`, transition atomique, 10 min) ; **refus** → `revoked` (`refuse_authorization_request`). Un médecin d'un autre hôpital ne voit ni n'approuve rien. | `security/authorizations.py`, `security/router.py` (GET `pending`, POST approuve/refuse), `emergency/service.py` (`authorization_inbox`), `frontend/{index.html,app.js}` | `test_ux_autorisation.py`, `test_integration_app.py` (adapté), `test_api_smoke.py` |
| 4 · Écran de l'agent | L'agent **sonde le statut toutes les 3 s** (`authorization-status`) ; à `active`, capture et recherche se **débloquent sans aucun code** (autorisation **résolue côté serveur**, `active_authorization_for`). Affiche statut + **temps restant** ; si refusée/expirée → message clair + **alternative non biométrique**. | `security/authorizations.py` (`case_authorization_status`, `active_authorization_for`), `emergency/service.py` (`run_search_for_agent`), `api/main.py` (statut + recherche sans `authorization_id`), `frontend/{index.html,app.js}` | `test_ux_autorisation.py`, `test_api_smoke.py` (parcours sans code, usage unique) |
| 5 · Sécurité conservée | Séparation agent/médecin, **hôpital vérifié**, liaison **dossier+agent+hôpital+finalité**, **expiration 10 min**, **usage unique** + consommation atomique, **anti-rejeu** de la demande (transition `WHERE status='pending'`), **journal d'audit** de chaque transition (`requested`/`activated`/`refused`/`expired`/`consumed`) **sans donnée biométrique**. | *(idem ci-dessus)* | `test_ux_autorisation.py` (une classe de test par règle) |

**Résultats** : `pytest` **375 passés, 3 ignorés** (environnement : visages externes
×2, Playwright ×1) ; **+18** nouveaux tests (`test_ux_autorisation.py`) ; tests
adaptés au nouveau flux : `test_api_smoke.py` (2), `test_integration_app.py` (3,
boîte « À autoriser » minimale). `ruff`/`bandit` **propres** sur le code modifié ;
`frontend/app.js` valide (`node --check`). Aucun chiffre d'évaluation ni CSV touché.

## Intégration finale (`feat/usecase-final`)

**Base = travail du coéquipier `aabdelbariee`** (fork `aabdelbariee/BioMedID`,
commit `2d598a3` sur `8959b9f`) : il a complété les **trois consentements**
distincts, l'autorisation avec **deux attestations + TOTP frais** liée à l'**agent
ayant ouvert le cas**, le **mode dégradé avec motif**, la **purge** des résultats
(`scripts/purge_results.py`), le frontend des cinq rôles, et porté la suite à
**~351 tests / ~95 % de couverture** (cf. `docs/BILAN_1HOPITAL.md`). Merci à lui.

Sur cette base, réappliqué/ajouté (branche `feat/usecase-final`) :

| Étape | Apport | Fichiers | Tests |
|---|---|---|---|
| 1 (cherry-pick `4d7278f`) | Protection B (rejet explicite d'une décision moteur hors `{candidate, inconclusive}`). Protection A (statut candidat vérifié avant provenance) **déjà couverte** par `eligible()` du coéquipier → helper redondant supprimé. | `security/access.py`, `emergency/service.py` | `test_run_authorized_search.py` |
| 2 (défense en profondeur) | `agent_id`/`hospital_id` **obligatoires** ; refus à l'usage des liages NULL (audité) ; **migration idempotente** `revoke_incomplete_authorizations` (appelée dans `build`). | `security/authorizations.py`, `access.py`, `router.py` | `test_authz_usecase.py` (binding NULL refusé, migration) ; `test_authorizations.py`, `test_no_leak.py`, `test_emergency.py` adaptés |

**Tests adaptés** (supposaient l'ancien binding optionnel) : `test_authorizations.py`
(10 appels), `test_authz_usecase.py` (10 appels + 4 nouveaux), `test_no_leak.py` (1),
`test_emergency.py` (1). `requirements-e3.txt` converti **UTF-16 → UTF-8 sans BOM**
(versions épinglées conservées).

### Données réelles et évaluation (étapes 2–5)

| Apport | Raison | Fichier | Test / vérification |
|---|---|---|---|
| Téléchargement **FVC2002 échantillons « B »** (DB1_B–DB4_B, 10 doigts × 8 images) depuis le site officiel BioLab | Empreintes réelles, jamais fabriquées ; sets « A » non publics | `data/FVC2002/*` (ignoré par Git) | `git check-ignore` OK ; 80 images/base |
| `prepare_data.py` : plans **principal** (DB1_B+DB2_B) / **secondaire** (4 bases), `--faces`/`--fingers`, LFW ≥ 4 images, ≈ 6 non-enrôlés, capteurs annotés, galerie réelle (jamais 100 forcé) | Adapter la galerie à ce qui existe vraiment (≈ 20 id.) | `scripts/prepare_data.py` | `py_compile` + `ruff` OK ; manifeste réel construit (graine 42) |
| `run_usecase_eval.py` : **intervalles bootstrap** (EER, rang-1, graine fixée), colonnes CSV `*_ci_low/high`, taille de galerie **identique** visage/empreinte/fusion, consommation des non-enrôlés, avertissement « galerie de N » | À N ≈ 20, aucun chiffre sans intervalle | `evaluation/run_usecase_eval.py` | `py_compile` + `ruff` OK ; chemin « à mesurer » exécuté sans torch |
| `data/README.md`, `docs/results/README.md` : source officielle, nature « B », capteurs par base, licence (« © 2001-2002 BioLab », aucune licence explicite) | Traçabilité des sources et conditions | `data/README.md`, `docs/results/README.md` | — |
| `rapport.md` §8/§10/§11 + `rapport.pdf` : données en place, métriques « à mesurer » (torch/Python 3.12 absent), limites FVC « B » et fusion optimiste, citation ICPR 2002 | Évaluation = résultats réels uniquement | `docs/rapport.md`, `docs/rapport.pdf` | — |

**Résolu (Python 3.12 installé) — évaluation réelle exécutée.** venv `py -3.12`,
`torch==2.2.2`+`facenet-pytorch` installés (poids VGGFace2 `20180402-114759-vggface2.pt`
récupérés via curl car l'`urllib` de Python échouait en TLS ; cache
`~/.cache/torch/checkpoints/`). `matplotlib==3.9.4` ajouté au venv pour les figures
(numpy re-épinglé à 1.26.4 ; `pip check` propre).

- **Tests complets (visage compris) : 357 passés, 3 ignorés, 0 erreur.** Ignorés
  (environnement, pas nos changements) : `test_real_face_integration` ×2 (jeu de
  visages externe `data_local` absent), `frontend/tests/test_workflow` ×1
  (Chromium/Playwright absent).
- **Évaluation réelle** (`usecase_metrics.csv` + `eer_by_experiment.png` +
  `rank1_by_experiment.png`) : graine 42, n_bits 256, **galerie 14 enrôlées + 6
  non enrôlées**. Clé légitime : visage rang-1 = 1,00 (EER 0,003) ; mauvaise clé :
  rang-1 ≈ 0 (EER ≈ 0,58) ; fusion rang-1 = 0,978. Intervalles bootstrap 95 %.
  Résultats **indicatifs** (petite galerie chimérique, fusion optimiste).
  `rapport.md`/`rapport.pdf` §10 mis à jour avec ces chiffres réels.
- **Correction d'interprétation** (§10 et §11, aucun chiffre ni CSV modifié) :
  (1) la fusion (rang-1 0,978) améliore l'**empreinte seule** (0,357) mais **pas**
  le **visage seul** (1,00) — poids 0,5/0,5 non optimisés, empreinte faible,
  9,3 % de requêtes fusionnées rejetées en qualité ; la fusion **n'a pas démontré
  de gain sur la meilleure modalité** (perspective : poids appris sur validation
  séparée + meilleur extracteur). (2) Propriété de sécurité BioHash **illustrée**
  (et non « démontrée ») : mauvaise clé → EER ≈ 0,5, rang-1 ≈ hasard 1/14 ≈ 0,07 ;
  « clé compromise » = témoin, aucune attaque. (3) Métriques sur **captures
  acceptées** (visage 15,8 % rejets) ; intervalles visage 1,00 [1,00–1,00]
  **dégénérés** (petite galerie, ~46 requêtes).

## Baseline initiale (avant portage)

Mesurée le 2026-12-18 sur `feat/usecase-1hopital` (état identique à `feat/security`) :

| Élément | Valeur |
|---|---|
| Tests sécurité (`backend/tests/security`) | **139 passés** |
| Couverture `backend/app/security` | **96 %** (access/audit/config/db/deps/errors/models/rbac/router à 100 %) |
| Tests fusion sans torch (fusion/orchestrator/service/api_response/contracts/face_decision) | **70 passés** |
| `ruff check backend/app/security backend/tests/security` | **0 erreur** |
| `bandit -r backend/app/security scripts/seed_demo_staff.py` | **0 problème** |
| Tests visage (`test_face*`, `test_real_face_integration`) | nécessitent `torch`+`facenet-pytorch` (non installés dans cet environnement) |
| `ruff check backend` (E3 inclus) | 52 erreurs **préexistantes** dans le code E3 (fusion/biometrics/évaluation) — hors périmètre, non corrigées pour ne pas modifier E3 |

Objectif de sortie : baseline non dégradée ; couverture ≥ 85 % sur `security/`,
`emergency/`, `biohash/` ; `ruff`/`bandit` sans erreur sur le périmètre porté.

---

## GARDÉ tel quel (réutilisé sans modification)

- `backend/app/security/` : auth (Argon2id, MFA TOTP, anti-rejeu TOTP), rbac
  (refus par défaut), replay (nonce+horodatage), audit chaîné HMAC, crypto
  AES-256-GCM, config (secrets hors code), errors, deps, db, models, router.
- `backend/app/biometrics/face.py` : extracteur d'embedding visage
  (MTCNN + InceptionResnetV1-VGGFace2). **Non modifié** (voir note BioHash).
- `backend/app/fusion/` : contracts, calibration, decision, orchestrator,
  api_response, service, face_adapter, face_decision.

---

## MODIFIÉ (corrections E2 du v2.5)

### Phase 1 — Corrections des autorisations et du résumé (§3.a–e)

| Correction | Raison | Fichier(s) | Test(s) |
|---|---|---|---|
| §3.a Autorisation liée à `case_id` + **agent désigné** + **hôpital** + **finalité** ; cycle `pending/active/consumed/expired/revoked` ; expire à **10 min** | Le v2.5 ne liait l'autorisation ni à l'agent ni à l'hôpital, et n'avait que 3 états (ttl 5 min) | `security/authorizations.py`, `security/schema.sql` (colonnes `agent_id`, `hospital_id`, `purpose`), `security/models.py` (`AuthorizationStatus`), `security/config.py` (ttl 600 s) | `test_authz_usecase.py::test_agent_non_designe_refuse`, `::test_autorisation_autre_hopital_refuse`, `::test_finalite_et_hopital_enregistres`, `::test_expiration_par_defaut_dix_minutes`, `::test_pending_puis_activation_puis_consommation`, `::test_revocation_bloque_la_recherche`, `::test_expiration_marque_le_statut` |
| §3.b Consommation **atomique à la première recherche réellement exécutée** ; une capture de mauvaise qualité ne consomme pas | Le v2.5 consommait avant le contrôle qualité | `security/authorizations.py` (`verify_search_authorization` lecture seule + `consume_search_authorization` atomique) | `::test_verify_ne_consomme_pas`, `::test_consume_apres_verify_puis_reutilisation_refusee` |
| §3.c Le compte qui **autorise ≠** le compte qui **capture** | Renforce la séparation au-delà du RBAC | `security/authorizations.py` (refus `agent_id == doctor`) | `::test_medecin_ne_peut_pas_se_designer_agent` |
| §3.d Résumé : le serveur **ne fait pas confiance au client** (décision ni `candidate_id`) ; provenance du candidat vérifiée depuis CE dossier + consentement | Le v2.5 acceptait `decision`/`candidate_id` du client | `security/authorizations.py` (`record_search_result`, `request_summary_access` revu), `security/access.py` (enregistrement du résultat), `security/router.py` (retrait de `decision`), `security/schema.sql` (table `authorized_search_results`) | `test_authorizations.py::test_resume_sans_resultat_de_recherche_refuse`, `::test_resume_candidat_non_concluant_refuse`, `::test_resume_candidat_hors_dossier_refuse`, `::test_resume_candidat_sans_consentement_refuse`, `::test_deux_decisions_distinctes_et_lecture_resume` |
| §3.e Séparation de `MANAGE_REFERENCES` en `manage_references_enrollment` (agent d'enrôlement) vs `manage_references_admin` (admin) | Enrôlement et administration des références étaient confondus | `security/rbac.py` | `test_rbac.py::test_chaque_case_de_la_matrice` (matrice 5×8 mise à jour) |

**Tests adaptés (justifiés) :** `test_rbac.py` (matrice : colonne `MANAGE_REFERENCES`
remplacée par les deux permissions) ; `test_authorizations.py` (accès résumé
désormais fondé sur la provenance serveur, non sur les champs du client).

Résultat Phase 1 : **157 tests sécurité passés** (139 → +18), couverture
`security/` **96 %**, `ruff`/`bandit` propres. Baseline non dégradée.

> §3.f (statuts d'identité actif/suspendu/révoqué, la révocation supprime le
> BioHash) est implémenté avec le magasin de références du module `enrollment/`
> (phase ultérieure), la permission admin `manage_references_admin` étant déjà en place.

---

## AJOUTÉ (nouveaux modules du cas d'usage)

### Phase 2 — `backend/app/biohash/` (§4.1)

| Fichier | Rôle | Test(s) |
|---|---|---|
| `biohash/core.py` | Projection aléatoire (clé hôpital → matrice déterministe par modalité via HKDF) + binarisation par signe ; comparaison par similarité de Hamming dans l'espace BioHash | `test_biohash.py` (déterminisme, auto-similarité, robustesse au bruit) |
| `biohash/config.py` | Clé BioHash chargée depuis `BIOHASH_HOSPITAL_KEY` (env) ou `secrets/biohash_hospital.key` — **jamais** en base ni en code | `test_biohash.py::test_load_key_*`, `::test_settings_from_env_*` |
| `biohash/search.py` | Recherche 1:N **dans l'espace BioHash** (références actives uniquement), sans toucher à l'extracteur E3 | `test_biohash.py::test_recherche_*` |

Propriétés prouvées par les tests : un BioHash d'une clé **n'est pas comparable**
à celui d'une autre clé (similarité ≈ 0,5, révocabilité) ; cloisonnement
visage/empreinte ; non-stockage du gabarit brut. **18 tests, couverture 89 %**,
`ruff`/`bandit` propres.

**Décision (documentée)** : `face.search_gallery` (E3, comparaison d'embeddings
bruts) **n'est pas modifié** pour ne pas casser l'extracteur ni ses tests ; la
recherche de galerie en espace BioHash est fournie par le nouveau module
`biohash/search.py`, utilisé par le parcours urgence. L'extracteur
`biometrics/face.py` reste la source des embeddings, projetés ensuite en BioHash.

### Phase 3 — `backend/app/biometrics/fingerprint.py` (moteur E1 manquant, §4.3)

| Fichier | Rôle | Test(s) |
|---|---|---|
| `biometrics/fingerprint.py` | Empreinte → **FingerCode** (banque de filtres de **Gabor** 8 orientations, tessellation 5 bandes × 16 secteurs → vecteur fixe **640**) → prêt pour BioHash. Contrôle qualité (avant-plan, contraste, taille). | `biometrics/test_fingerprint.py` (taille fixe, déterminisme, pouvoir discriminant, qualité, sérialisation, chemin PNG) |
| `requirements-e1.txt` | Dépendances E1/BioHash (numpy/scipy/scikit-image/Pillow), **sans** torch | — |

Nouveau fichier (E1 était absent du v2.5) : **n'altère pas** E3. **10 tests,
couverture 94 %**, `ruff`/`bandit` propres. Point de référence estimé par
centroïde de l'avant-plan (simplification honnête documentée dans le module).

### Phase 4 — base applicative + `backend/app/enrollment/` (§4.4, §3.e, §3.f)

| Fichier | Rôle | Test(s) |
|---|---|---|
| `db/models.py`, `db/base.py` | Base **applicative** SQLAlchemy/SQLite, **séparée** de la sécurité : `patients`, `biometric_references` (**BioHash chiffré**, jamais de gabarit brut), `consents`, `medical_summaries` (fictif), `emergency_cases`, `temporary_identities` | `app/test_enrollment.py` |
| `enrollment/service.py` | Enrôlement volontaire : **consentement explicite/révocable (opt-out)** → BioHash → chiffrement AES-256-GCM → stockage sous **pseudonyme** ; cycle de vie actif/suspendu/révoqué | `app/test_enrollment.py` (consentement, non-fuite de vecteur, séparation agent/admin, suspension/réactivation, **révocation ⇒ BioHash supprimé**) |

Implémente **§3.e** (l'agent d'enrôlement crée/gère le consentement ;
l'administrateur suspend/réactive/révoque) et **§3.f** (statuts actif/suspendu/
révoqué ; la **révocation supprime le BioHash** : `encrypted_blob`/`nonce`/
`key_version` mis à NULL). **11 tests, couverture 96 %**, `ruff`/`bandit` propres.

### Phase 5 — `backend/app/emergency/` (parcours UC-02 complet, §4.5)

| Fichier | Rôle | Test(s) |
|---|---|---|
| `emergency/service.py` | Parcours urgence : ouverture dossier → autorisation médecin (sécurité) → **capture + qualité** → **anti-rejeu** → **vérification** puis **consommation atomique** (seulement si capture exploitable, §3.b) → **recherche 1:N BioHash** → **fusion** (E3 réutilisée) → libellé de résultat → provenance → dossier/identité temporaire ; 2e décision (résumé minimal) ; alternative non biométrique (saisie manuelle). | `app/test_emergency.py` |

Résultat **toujours non confirmé** et parmi « candidat non confirmé » /
« non concluant » / « désaccord » / « ambigu ». Mode **dégradé** (une modalité,
seuil plus strict). Prouve : correspondance, non concluant → **identité
temporaire**, désaccord, dégradé, **mauvaise capture ⇒ autorisation non
consommée**, agent non désigné refusé, 2e décision + résumé. **7 tests,
couverture 97 %**, `ruff`/`bandit` propres.

> Seuils (`DEFAULT_THRESHOLD`, `DEGRADED_THRESHOLD`, marges, poids) **provisoires**,
> à valider sur données réelles (« à mesurer ») — documentés dans le module.
> `fusion/` et `biometrics/face.py` (E3) **réutilisés sans modification**.

**État des tests après Phase 5** : **273 tests passés** hors visage (sécurité +
biohash + empreinte + app + fusion). Les tests visage (`test_face*`) nécessitent
`torch`/`facenet-pytorch`, non installés dans cet environnement (baseline inchangée).

### Phase 6 — API FastAPI + frontend minimal (§4.6)

| Fichier | Rôle | Test(s) |
|---|---|---|
| `api/main.py` | Application FastAPI : fabrique `create_app(ctx)` **injectable** (testable sans torch) ; monte la sécurité E2 + routes E4 (enrôlement, cycle de vie références, recherche urgence, résumé, identité temporaire, santé) + frontend | `app/test_api_smoke.py` |
| `api/extractors.py` | Extraction capture→vecteur ; moteur visage **chargé paresseusement** (503 si torch absent), empreinte toujours disponible ; capture brute effacée | `app/test_api_smoke.py::test_face_sans_moteur_renvoie_503` |
| `frontend/index.html`, `app.js`, `style.css` | Frontend minimal HTML/JS, une section par rôle (enrôlement, urgences, médecin, admin, auditeur) ; en-têtes anti-rejeu + Bearer ; n'affiche aucune biométrie | (démo) |

Parcours API **de bout en bout** prouvé sans torch (empreinte seule → mode
dégradé) : MFA → enrôlement → autorisation → recherche 1:N → **candidat non
confirmé** → 2e décision → résumé → audit. **5 tests d'intégration API**,
`ruff`/`bandit` propres, `frontend/app.js` valide (`node --check`).

**État des tests après Phase 6** : **278 tests passés** hors visage.

### Phase 7 — Données réelles + harnais d'évaluation (§5)

| Fichier | Rôle | Test(s) |
|---|---|---|
| `evaluation/usecase/metrics.py` | Métriques **pures** : FAR/FRR, EER, rang-1, taux de rejet qualité | `evaluation/test_eval_usecase.py` |
| `evaluation/usecase/experiment.py` | Protocole : scoring brut (cosinus) ou BioHash (Hamming), scénarios de clé (légitime/mauvaise/compromise), fusion score-level | `evaluation/test_eval_usecase.py` |
| `evaluation/run_usecase_eval.py` | Entrée exécutable : extrait features (FaceNet + FingerCode), lance 12+ expériences, écrit `docs/results/usecase_metrics.csv` + figures ; **scaffold « à mesurer »** si prérequis absents | — (script) |
| `scripts/prepare_data.py` | Construit le **manifeste chimérique** (LFW auto + FVC2002 manuel) ; **n'invente aucune donnée**, annonce ce qui manque | — (script) |
| `data/README.md` | Où déposer FVC2002/LFW/Yale, licences à annoter | — |
| `docs/results/README.md` + `usecase_metrics.csv` | Plan d'expériences + scaffold honnête (tout « à mesurer ») | — |
| `.gitignore` | `data/*` ignoré sauf `README.md` ; manifeste jamais commité | — |

**Réalité de cet environnement** : `torch`/`facenet-pytorch` et FVC2002 absents →
les métriques réelles restent **« à mesurer »** (aucun chiffre fabriqué). Les
**calculs** sont prouvés corrects par **5 tests** sur vecteurs synthétiques
étiquetés (clé légitime discrimine ; mauvaise clé effondre la reconnaissance ;
fusion combine les modalités). `ruff`/`bandit` propres.

**État des tests après Phase 7** : **283 tests passés** hors visage.

### Phase 8 — Rapport + mise à jour de la documentation (§6)

| Fichier | Rôle |
|---|---|
| `docs/rapport.md` | **Rapport complet** (français) : résumé, contexte, périmètre (pourquoi 1:N, hôpital unique), acteurs, cas d'usage en 2 phases + exemple fil rouge + table d'échecs, biométrie vs alternatives, architecture/BioHash/fusion, données + conformité Maroc (loi 09-08, CNDP, AIPD, tableau à valider), sécurité (STRIDE mis à jour), évaluation (réel = « à mesurer »), limites honnêtes, perspectives, conclusion, glossaire, sources |
| `docs/make_pdf.py` + `docs/rapport.pdf` | Convertisseur Markdown→PDF (fpdf2, police Unicode) et **PDF généré** |
| `requirements-docs.txt` | `fpdf2` (génération du PDF) |
| `README.md` | Réécrit pour le cas d'usage : parcours, architecture, **comment lancer** (backend, front, tests, couverture, évaluation), limites |
| `docs/SECURITE_E2.md` | Matrice RBAC (références scindées), STRIDE enrichi (linkabilité BioHash, autorisation liée/10 min/atomique, provenance du résumé), politique de clés (`BIOHASH_HOSPITAL_KEY`) |
| `docs/CONTRATS_SECURITE.md` | Signatures d'autorisation mises à jour (verify/consume séparés, provenance du résumé), §11 sur les modules BioHash/enrôlement/urgence |

**État des tests après Phase 8** : inchangé (**283** hors visage ; documentation
uniquement). PDF rendu et vérifié (accents, tableaux, semi-graphiques corrects).

### Phase 9 — Contrôle qualité final (§7)

- **Aucun secret / `.env` / `*.db` / donnée biométrique / template dans Git** :
  vérifié par `git ls-files` (seul `data/README.md` sous `data/`).
- **Couverture** (objectif ≥ 85 %) : `security/` 95 %, `emergency/` 97 %,
  `biohash/` 93 % (dont `search.py` porté à 100 % par un test de branches
  d'erreur), `enrollment/` 95 %. **TOTAL 95 %**.
- **ruff / bandit propres** sur tout le code ajouté/modifié (les 18 avertissements
  `ruff` restants sont dans des scripts `evaluation/*.py` **préexistants** — base
  de référence inchangée, non touchée). **Bandit : aucun problème.**
- **Baseline non dégradée** : les 139 tests sécurité et 70 tests fusion de départ
  restent verts.

**État des tests après Phase 9** : **284 tests passés** hors visage. Les tests
visage (`test_face*`) exigent `torch`/`facenet-pytorch` (absents ici) : baseline
inchangée.

### Phase 10 — Corrections suite à la revue de code

| Sévérité | Correction | Fichier | Test |
|---|---|---|---|
| important | Une capture de **mauvaise qualité/format** (`FingerprintError`/`BioHashError`) renvoyait un **500**. Convertie en `InputValidationError` (**422**) au bord API ; l'extraction précédant la consommation, l'autorisation **n'est pas épuisée** | `api/main.py` (`_captures_from_uploads`) | `test_api_smoke.py::test_capture_mauvaise_qualite_renvoie_422_pas_500` |
| important | Les colonnes ajoutées (`agent_id`/`hospital_id`/`purpose`) n'étaient **pas migrées** sur une base préexistante (`CREATE TABLE IF NOT EXISTS` seul). Ajout d'une **migration idempotente** `ADD COLUMN` | `security/db.py` (`_migrate_added_columns`) | `test_db_migration.py` |
| nit | En-tête `X-Timestamp` non numérique → **500**. Parse sécurisé → **422** | `api/main.py` (`_parse_timestamp`) | `test_api_smoke.py::test_horodatage_non_numerique_renvoie_422` |
| nit | L'éval réutilise désormais le `min_faces` du manifeste (indices LFW cohérents) au lieu d'un `3` codé en dur | `scripts/prepare_data.py`, `evaluation/run_usecase_eval.py` | — |

Nits **non corrigés** (justifiés) : (a) `emergency/service.py` enregistre la
provenance avant la revérification de statut dans `_update_case` — déclencheur
**impossible** (la galerie ne renvoie que des patients actifs dans le même appel),
code défensif ; (b) `access.py::run_authorized_search` lèverait sur une décision
de moteur hors `{candidate, inconclusive}` — le moteur E3 réel ne renvoie que ces
deux valeurs (la nuance est portée par `reason_code`).

**État des tests après Phase 10** : **288 tests passés** hors visage.
`ruff`/`bandit` propres sur le code modifié.

### Phase 11 — Les deux nits différés, corrigés avec test

| Correction | Fichier | Test |
|---|---|---|
| **Revérification du statut du candidat AVANT l'écriture de provenance** : un candidat dont le patient n'est plus ACTIF (réf. encore active, état incohérent) est rétrogradé en « non concluant » ; provenance, audit et dossier restent cohérents, l'accès résumé est refusé | `emergency/service.py` (`_candidate_is_active`) | `test_emergency.py::test_candidat_patient_suspendu_retrograde_avant_provenance` |
| **Rejet EXPLICITE d'une décision de moteur hors `{candidate, inconclusive}`** (au lieu d'un échec incident dans `record_search_result`) ; la provenance n'est pas écrite | `security/access.py` (`run_authorized_search`) | `test_run_authorized_search.py` (décision invalide rejetée / valide acceptée) |

**État des tests après Phase 11** : **291 tests passés** hors visage.
`ruff`/`bandit` propres.
