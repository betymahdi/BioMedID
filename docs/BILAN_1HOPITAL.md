# BioMed-ID · Bilan et guide de la branche hôpital

**18 décembre 2026 · Simulation académique · Un hôpital · Recherche 1:N**

La référence métier est le rapport fourni, *BioMed-ID Rapport cas d’usage et perspectives*, neuf pages.
Le lien et le dépôt distant désignent `feat/usecase-1hopital` avec le chiffre 1.
L’analyse porte sur le [dernier commit d’Ibtissam](https://github.com/betymahdi/BioMedID/commit/8959b9f18020f550c8d43ce8eab377e9983ecd32).
Au relevé, la branche comptait 11 commits propres et un commit de retard sur `main`. Les travaux locaux
conservent cette base, les cinq rôles, les deux bases SQLite et les moteurs existants.

## Bilan transmis avant les modifications

| Rapport | État au départ | Travail effectué sur la branche locale |
|---|---|---|
| §§ 1 à 4 · périmètre | Hôpital unique, patient pseudonymisé, cinq rôles et recherche 1:N opérationnels | Contrôle de l’établissement de l’acteur dans les deux routeurs. Le serveur relit le rôle du personnel. |
| § 5.1 · choix | Un accord global à l’envoi des captures | Vérification d’identité et remise de la notice v2, puis trois choix distincts. Le reçu préalable appartient à l’agent et sert une fois. Les alertes sans accord de résumé sont écartées. |
| § 5.1 · droits | Suspension, réactivation et révocation des références déjà présentes dans les services | Consultation des choix et retrait via l’agent d’enrôlement. Gestion des références par l’administrateur. Le retrait efface les BioHash et bloque la lecture. |
| § 5.2 · ouverture et autorisation | Ouverture disponible dans le service. Agent facultatif dans la couche générique. MFA à la connexion | Ouverture avant capture par les urgences. Le médecin indique le motif, atteste les deux conditions et valide un TOTP neuf. L’agent actif doit avoir ouvert le cas. La finalité, le cas et l’établissement sont contrôlés. |
| §§ 5.2 et 5.3 · comparaison | Contrôle qualité, consommation atomique et fusion déjà présents. Motif dégradé absent | Vérification avant extraction et juste avant consommation, 10 minutes maximum. Reprise après rejet qualité. Une capture exige un motif, deux activent la fusion. Un meilleur candidat hors intersection bloque une proposition contradictoire. |
| §§ 5 et 6 · suite | Provenance et seconde autorisation présentes, consentement déduit du résultat. Identité temporaire possible | Résumé limité, accord explicite et de nouveau vérifié à la lecture, habilitation liée au dernier résultat et au médecin. Identité temporaire et indication de la procédure habituelle. Information au réveil et opposition enregistrées. |
| §§ 7 et 8 · données | BioHash, AES-GCM, clés externes et schémas SQLite en place | Version de projection liée à la clé, profils séparés par modalité, formulaires bornés en mémoire, migration additive, expiration des résultats et outil de purge. |
| § 9 · sécurité | Argon2id, TOTP, contrôle des rôles, nonce et audit HMAC présents. Jetons visibles dans les réponses brutes de l’interface | Compteur TOTP atomique commun à la connexion et à l’autorisation, déconnexion, erreurs expurgées, jetons en mémoire dans l’onglet, contrôle d’intégrité et retrait des codes d’autorisation de la vue d’audit. |
| § 10 · évaluation | Protocole esquissé. Une seule configuration de fusion calculée et appariement fragile | Douze configurations, taille par galerie, images LFW à taille compatible, TIFF pour FVC, appariement par sujet, sorties du mode dégradé. Les mesures sur captures indépendantes restent à réaliser. |
| §§ 11 à 13 · limites et perspectives | Prototype expérimental | Seuils provisoires et limites maintenus. Multi-hôpitaux, 1:1, mobile, détection des présentations frauduleuses, gestion matérielle des clés et accès exceptionnel restent des perspectives. |

### Historique des contributions d’Ibtissam

| Commits, dans l’ordre | Apport réutilisé |
|---|---|
| `cd90b89`, `17ae941` | État de départ et durcissement des autorisations et de la provenance du résumé |
| `ae0aabe`, `c16d65e` | Projection BioHash, comparaison de Hamming et FingerCode par filtres de Gabor |
| `ffc70cf`, `09330a3` | SQLAlchemy, enrôlement, gestion des références et parcours d’urgence |
| `2750f0c`, `d980aa8` | API FastAPI, interface des cinq rôles, préparation des paires chimériques et calcul des métriques |
| `df913f7`, `c8e5e17`, `8959b9f` | Rapport du dépôt, contrôles qualité et corrections de revue |

### Plan et vérification

1. Reproduire les tests et identifier les dépendances manquantes. Le fichier principal était vide. Deux tests supposaient FaceNet absent, deux autres dépendaient de cinq dossiers externes.
2. Compléter les services et les contrats HTTP, migrer les colonnes sans effacer les bases, conserver les mécanismes de sécurité existants.
3. Raccorder les cinq écrans, puis tester les décisions du médecin, la consommation unique et les refus.
4. Tester en navigateur avec deux scénarios, vérifier les douze expériences et séparer les essais de fonctionnement des mesures de performance.

## Essai reproductible sur Mac

Le [README](../README.md) explique le démarrage. Le serveur de démo écoute uniquement sur
[127.0.0.1:8001](http://127.0.0.1:8001) en HTTP local. Chaque onglet conserve sa propre session.
Dans Mots de passe sur Mac, créer une fiche par compte avec son identifiant exact et configurer
son code de vérification à partir du secret local correspondant. Ne transmettre ni secret ni mot de passe.
L’actualisation de la page efface la session de l’onglet.

1. **Enrôlement · `STF_enrollment`**. Pour une patiente fictive, renseigner les vérifications, puis les trois accords afin de tester le parcours complet. Charger le portrait fictif et, si disponible, l’empreinte artificielle. Utiliser une alerte fictive. Noter le pseudonyme produit.
2. **Urgences · `STF_emergency`**. Ouvrir un cas vierge. Transmettre son identifiant au médecin. Les captures restent désactivées.
3. **Médecin · `STF_doctor`**. Consulter le cas, saisir par exemple « Exercice fictif, patiente inconsciente sans document, recherche nécessaire aux soins simulés ». Confirmer les deux attestations et attendre le renouvellement du TOTP de connexion. Transmettre uniquement le code d’autorisation au rôle urgences.
4. **Urgences**. Vérifier l’autorisation, charger les mêmes fichiers de test et lancer la recherche. Avec le portrait seul, choisir le mode dégradé et préciser « Empreinte indisponible dans cet exercice ». Un fichier rejeté permet une reprise avec la même autorisation encore valide.
5. **Médecin**. Actualiser le résultat. Si un candidat apparaît, justifier séparément la consultation des alertes, par exemple « Vérifier les allergies déclarées de la patiente fictive ». Le résultat reste non confirmé. Les alertes sont masquées au bout de 60 secondes ou si l’onglet est masqué. Sans candidat, utiliser l’identité temporaire. Au réveil, consigner l’information et la réponse de la patiente.
6. **Administration · `STF_admin`**. Tester la suspension d’une référence, puis sa réactivation. La suppression et le retrait sont définitifs dans la démo.
7. **Audit · `STF_auditor`**. Examiner les événements et le résultat de la vérification HMAC.

**Essais négatifs**. Refuser l’accord d’urgence exclut la patiente de la galerie. Refuser seulement
le résumé permet la recherche si elle est consentie, mais bloque le résumé. Réutiliser une autorisation
déjà consommée est refusé. L’opposition bloque le cas concerné. Pour le retrait global, passer par
l’agent d’enrôlement. Ces opérations restent distinctes, car un candidat biométrique demeure incertain.

## Reprise des données

- Arrêter le serveur et sauvegarder ensemble les deux bases et leurs clés avant une migration.
  Sur une installation existante, conserver la configuration d’origine et les chemins
  `APP_DB_PATH` et `SECURITY_DB_PATH`. Le lancement personnalisé reste disponible avec
  `python -m uvicorn backend.app.api.main:build_default_app --factory --host 127.0.0.1 --port 8001`
  après chargement des variables d’environnement.
- Les ajouts de colonnes sont idempotents. Un ancien consentement global ne fournit aucune preuve des trois choix.
  Les anciennes références restent en base mais sont exclues du nouveau parcours. Prévoir un nouvel
  enrôlement volontaire avec de nouvelles captures. Les anciens codes sans attestations sont inutilisables.
- La version de projection distingue les clés BioHash par un identifiant HMAC tronqué et authentifié
  dans les métadonnées du chiffrement. Lors d’une rotation, arrêter le serveur, remplacer la clé de
  projection dans le stockage local protégé, redémarrer, révoquer les anciennes références et procéder
  aux nouveaux enrôlements. La clé AES de chiffrement possède son propre cycle de versionnement.
- Les captures n’ont pas de fichier applicatif persistant. Limites de 10 Mio par fichier et 16 mégapixels.
  Les références sont retirées logiquement de SQLite lors de la révocation. La suppression physique
  des sauvegardes et l’effacement garanti de la mémoire du processus restent hors du prototype.

## Durées proposées pour cette simulation

| Donnée | Règle |
|---|---|
| Images et descripteurs | Mémoire pendant la requête. Les fichiers sources sélectionnés sur le Mac restent sur le Mac. |
| Références | Jusqu’au retrait ou à la suppression. Les choix horodatés sont conservés comme preuve pendant l’exercice. |
| Autorisation de recherche | Dix minutes au maximum et une seule comparaison. |
| Droit de lecture | Dix minutes par défaut, pour ce cas, ce candidat, ce résultat et ce médecin. |
| Résultat | Accessible 24 h au plus, puis masqué. Purge hors ligne décrite ci-dessous. |
| Résumé fictif, dossier et journal chaîné | Jusqu’à la fin de l’exercice de démonstration. Archivage ou suppression des bases de démo à décider explicitement par le responsable. |

La durée de 24 h est une hypothèse locale. Le rapport demande une durée courte sans fixer de chiffre.
L’expiration d’accès est automatique. Pour purger le stockage de la démo locale, serveur arrêté,
exécuter `python -m scripts.purge_results` pour compter les résultats expirés, puis ajouter `--apply`
uniquement pour effectuer la purge. La commande retire les résultats périmés, le motif de dégradation et
les droits correspondants. Elle conserve les oppositions, les dossiers, les consentements et la chaîne d’audit.

## Preuves et limites de validation

- Installation indépendante Python 3.12, contrôle des dépendances par `pip check`, API Uvicorn et moteur visage disponibles sur la machine de test.
- **351 tests réussis, 2 ignorés**. Couverture cumulée de **95 %** sur `security`, `biohash` et `emergency`. Deux avertissements de dépréciation FastAPI et Starlette. Les tests de visages connus et inconnus attendent le dossier externe `data_local`.
- Deux passages dans Chrome, avec empreinte seule puis avec visage et empreinte. Test sur bases temporaires et cinq sessions. Les largeurs vérifiées vont de 390 à 1 280 pixels. Réutiliser les mêmes fichiers vérifie le circuit fonctionnel.
- Ruff passe sur les fichiers Python modifiés. Bandit ne remonte aucun problème dans les modules contrôlés. Le balayage plus large de `evaluation/` relève 18 signalements Ruff dans les anciens scripts indépendants du protocole hôpital.
- Les douze expériences ont été exécutées sur 100 identités vectorielles artificielles dans un répertoire temporaire. Aucune mesure synthétique n’a été inscrite au CSV des résultats réels.
- Restent à obtenir les corpus autorisés LFW et FVC2002, à vérifier les licences, à ajuster les profils sur un jeu de validation distinct, puis à mesurer FAR, FRR, EER, rang 1, rejets et effet du mode dégradé. Les profils par modalité utilisent pour le moment les bornes naturelles de Hamming. Les seuils existants de 0,68 et 0,72 et la marge de 0,03 restent expérimentaux.
- Toute utilisation réelle exigerait notamment une revue du cadre applicable, des durées, des droits et de l’infrastructure TLS. Cette démonstration locale n’établit aucune aptitude clinique ou conformité réglementaire.
