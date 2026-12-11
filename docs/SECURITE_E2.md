# Sécurité E2 — conception, menaces, preuves et limites

Partie E2 (Cybersécurité, cryptographie, contrôle d'accès) du prototype
**académique et fictif** BioMed-ID. Ce document accompagne le code de
`backend/app/security/` et les tests de `backend/tests/security/`.

> Honnêteté : BioMed-ID est une **simulation**. Aucune donnée réelle, aucun
> patient réel, un seul hôpital fictif. Les protections ci-dessous sont réelles
> dans le code mais le système n'a **aucune valeur juridique ni clinique**.

## 1. Matrice RBAC (source unique : `rbac.ROLE_PERMISSIONS`)

| Rôle | Enrôlement | Recherche 1:N | Autoriser recherche | Résumé médical | Gérer comptes | Gérer références | Lire audit |
|---|:--:|:--:|:--:|:--:|:--:|:--:|:--:|
| `enrollment_agent` | Oui | Non | Non | Non | Non | Oui* | Non |
| `emergency_agent` | Non | Oui** | Non | Non | Non | Non | Non |
| `doctor` | Non | Non | Oui | Oui*** | Non | Non | Non |
| `admin` | Non | Non | Non | Non | Oui | Oui | Non |
| `auditor` | Non | Non | Non | Non | Non | Non | Oui |

\* mise à jour encadrée · \** uniquement avec autorisation médicale valide ·
\*** seconde décision distincte. **Refus par défaut** : toute permission non
listée est refusée. Preuve : `test_rbac.py::test_chaque_case_de_la_matrice`
(5 rôles × 7 permissions) et `test_integration_app.py` (refus via l'API).

## 2. Modèle de menaces STRIDE

| Menace | Contre-mesure (code) | Preuve (test) | Risque résiduel honnête |
|---|---|---|---|
| **Usurpation** du personnel | argon2id + TOTP, login en 2 étapes, sessions signées + révocables, statut revérifié à chaque requête | `test_auth.py` (login, suspension, révocation) | Vol de session valide ou de poste ; phishing du TOTP. |
| **Rejeu** de requêtes | nonce `X-Request-Id` haché à usage unique + horodatage ±60 s ; anti-rejeu TOTP (dernier pas) | `test_replay.py`, `test_auth.py::test_totp_rejeu_refuse`, `test_integration_app.py::test_nonce_rejoue_sur_autorisation` | Fenêtre de tolérance d'horloge ; magasin de nonces en mémoire/SQLite local. |
| **Fuite des références** biométriques | AES-256-GCM par gabarit, nonce unique, AAD liant les métadonnées, clé hors base et hors Git | `test_crypto.py`, `test_no_leak.py::test_t03_*` | Compromission du serveur **et** de la clé ; copie disque hors périmètre. |
| **Fausse identité proposée** | décision E3 toujours `unconfirmed` ; résumé = seconde décision distincte ; candidat ambigu refusé | `test_authorizations.py::test_resume_exige_candidat_non_ambigu`, `test_integration_app.py` | Faux positifs biométriques résiduels ; pas de test anti-spoofing (PAD) réel. |
| **Accès médical abusif** | RBAC strict, autorisation médecin préalable, grant lié à case_id+candidat+médecin, tout audité | `test_authorizations.py::test_deux_decisions_distinctes_et_lecture_resume`, `test_integration_app.py::test_admin_ne_lit_pas_le_resume_ni_l_audit` | Abus par un médecin légitime (habilité) ; collusion. |
| **Altération des logs** | audit chaîné HMAC-SHA256, lecture auditeur seule, champs sur liste blanche | `test_audit.py::test_chaine_detecte_une_modification` / `..._suppression` | Administrateur système malveillant avec accès à la clé HMAC. |
| **Indisponibilité** | erreurs maîtrisées (4xx/5xx), soins jamais bloqués par BioMed-ID | `test_config.py`, gestionnaires d'erreurs | DoS applicatif/infra non traité (hors périmètre prototype). |
| **Recherche hors urgence** | autorisation médicale obligatoire, courte, à usage unique, vérifiée **avant** le moteur | `test_integration_app.py::test_recherche_sans_autorisation_moteur_jamais_appele` | Usage abusif par un médecin habilité qui autorise à tort. |

## 3. Politique des clés

- **Stockage** : variables d'environnement uniquement (`APP_MASTER_KEY`,
  `AUDIT_HMAC_KEY`, `SESSION_SECRET`), jamais dans le code ni dans Git. La clé de
  chiffrement des secrets TOTP est **dérivée** de la clé maîtresse par HKDF-SHA256
  (séparation de domaine).
- **Rotation** : trousseau versionné (`APP_MASTER_KEY_V2`, …,
  `APP_MASTER_KEY_ACTIVE`). Les nouveaux gabarits sont chiffrés avec la version
  active ; les anciens restent déchiffrables tant que leur version est présente.
  Preuve : `test_crypto.py::test_rotation_de_key_version`.
- **Hors Git** : `.gitignore` exclut `.env`, `*.key`, `*.pem`, `secrets/`,
  `*.db`, les datasets et fichiers biométriques. Secrets de démo générés
  aléatoirement et écrits dans `secrets/` (ignoré).

## 4. Limites honnêtes

- **SQLite n'est pas un coffre-fort** : il protège contre la lecture applicative
  fortuite, pas contre un accès disque privilégié. La vraie protection vient du
  chiffrement des gabarits et du fait que la clé est hors base.
- **Pas d'anti-spoofing (PAD)** : aucune détection de photo imprimée, masque ou
  faux doigt. Les attaques par présentation sont un risque résiduel non traité.
- **TLS en localhost** : le prototype tourne en local ; HTTPS/TLS doit être
  assuré par l'infrastructure (reverse-proxy) en déploiement. **Aucun mTLS ni
  PKI complète n'est prétendu.**
- **Administrateur système malveillant** : qui possède la clé et le disque peut
  tout compromettre ; la séparation des secrets limite mais n'élimine pas ce risque.
- **Compromission de session** : un jeton volé reste utilisable jusqu'à
  expiration ou révocation ; la révocation existe mais suppose une détection.
- **Anti-rejeu local** : le magasin de nonces est local (SQLite) ; un déploiement
  multi-instances exigerait un magasin partagé.

## 5. Contribution E2 à la PIA simplifiée

- **Finalité et minimisation** : seules les métadonnées utiles sont conservées en
  clair ; les gabarits sont chiffrés ; le frontend ne reçoit aucune biométrie.
- **Flux et acteurs** : accès strictement par rôle, autorisation médicale
  préalable, double décision pour le résumé, le tout tracé.
- **Risques traités vs résiduels** : voir STRIDE §2 ; les risques résiduels (PAD,
  admin malveillant, faux positifs) sont assumés et documentés.
- **Distinction implémenté / simulé** : l'accès exceptionnel au résumé est un
  mécanisme **simulé** de confiance numérique, sans valeur juridique.

## 6. Traçabilité des exigences SEC-01 à SEC-14

| Exigence | Contrôle (module) | Preuve (test) |
|---|---|---|
| SEC-01 Auth mdp + TOTP | `auth.py` (argon2id, pyotp) | `test_auth.py::test_login_complet_*`, `::test_secret_totp_chiffre_au_repos` |
| SEC-02 RBAC refus par défaut | `rbac.py`, `deps.py` | `test_rbac.py`, `test_integration_app.py` |
| SEC-03 Séparation personnel/biométrie | `auth.py` vs `crypto.py`/`access.py` | `test_integration_app.py::test_handoff_reel_vers_e3` |
| SEC-04 Confidentialité AES-GCM | `crypto.py` | `test_crypto.py`, `test_no_leak.py::test_t03_*` |
| SEC-05 Intégrité/transport TLS | documenté (§4) | — (honnêtement non testé : localhost) |
| SEC-06 Anti-rejeu | `replay.py`, `auth.py` | `test_replay.py`, `test_auth.py::test_totp_rejeu_refuse` |
| SEC-07 Audit des événements | `audit.py`, `access.py` | `test_audit.py`, `test_integration_app.py::test_parcours_complet` |
| SEC-08 Protection de l'audit | `audit.py` (HMAC, auditeur) | `test_audit.py::test_chaine_detecte_*`, `::test_lecture_reservee_a_l_auditeur` |
| SEC-09 Entrées & limites | `config.py`, `errors.py`, modèles pydantic, verrouillage | `test_auth.py::test_verrouillage_apres_essais`, `test_deps.py` |
| SEC-10 Repli (mdp+TOTP, inconnu) | `auth.py` (2 étapes) | `test_integration_app.py::test_jeton_partiel_refuse_sur_route_protegee` |
| SEC-11 Cycle de vie des références | `access.py` (actif seul), `auth.py` (comptes) | `test_integration_app.py::test_parcours_complet`, `test_auth.py::test_compte_suspendu_*` |
| SEC-12 Traçabilité des décisions | `access.py` (audit sans biométrie) | `test_no_leak.py::test_t17_*` |
| SEC-13 Autorisation préalable | `authorizations.py` (usage unique atomique) | `test_authorizations.py`, `test_integration_app.py::test_recherche_sans_autorisation_*` |
| SEC-14 Accès résumé simulé | `authorizations.py` (grant, 2e décision) | `test_authorizations.py::test_deux_decisions_distinctes_*`, `test_integration_app.py::test_medecin_resume_sans_candidat_refuse` |

## 7. Rejouer les preuves

Voir la section « Sécurité » du `README.md` pour les commandes
(`pytest`, couverture, `ruff`, `bandit`, scan de secrets).
