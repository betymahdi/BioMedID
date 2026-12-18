# Contrats de sécurité E2 — pour E4 (et E1/E3)

Ce document décrit **comment brancher** la couche sécurité (partie E2) écrite
dans `backend/app/security/`. Il fixe les signatures exactes, les codes d'erreur
et l'ordre d'appel recommandé. E2 fournit des **briques réutilisables** ; E4
écrit les routes métier (dont `POST /emergencies/search`) et le stockage des
références chiffrées.

> Rappels contrats E3 : gabarit facial = **512 float32 L2 = 2048 octets**, format
> `float32-l2-512-v1`, `engine_version` `2.6.0` ; la réponse 1:N a toujours
> `identity_status = "unconfirmed"`. E2 ne modifie jamais `fusion/` ni
> `biometrics/`.

> **Portage (cas d'usage « un seul hôpital, 1:N, BioHash »).** Les routes métier
> E4 sont désormais **implémentées** dans le dépôt : `backend/app/api/` (FastAPI),
> `enrollment/`, `emergency/`, `biohash/` (voir §11). Les gabarits ne sont plus
> stockés bruts **ni chiffrés tels quels** : on stocke un **BioHash** (projection
> clé hôpital) **puis** chiffré AES-256-GCM. Détails et tests :
> `docs/CHANGELOG_USECASE.md`.

## 1. Câblage initial

```python
from backend.app.security.config import SecuritySettings
from backend.app.security.db import open_security_db, init_security_db
from backend.app.security.access import SecurityServices

settings = SecuritySettings.from_env()          # lit APP_MASTER_KEY, AUDIT_HMAC_KEY, SESSION_SECRET…
conn = open_security_db(settings.db_path)        # connexion + schéma SQLite E2
services = SecurityServices.build(conn, settings)  # auth, authz, replay, crypto, audit
```

Monter les routes E2 et les gestionnaires d'erreurs :

```python
from fastapi import FastAPI
from backend.app.security.router import build_security_router
from backend.app.security.deps import install_exception_handlers

app = FastAPI()
install_exception_handlers(app)                  # SecurityError -> {schema_version, error:{code,message}}
# emergency est le service EmergencyService du même AppContext.
app.include_router(build_security_router(services, emergency, hospital_id=biohash.hospital_id))
```

## 2. Chiffrement des gabarits (SEC-04) — pour l'enrôlement

```python
from backend.app.security.crypto import TemplateCrypto
crypto = TemplateCrypto(settings)               # ou services.crypto

rec = crypto.encrypt_template(
    template_bytes,                              # bytes du gabarit (2048 o pour le visage)
    patient_id="PAT_001", modality="face",      # "face" | "fingerprint"
    template_format="float32-l2-512-v1", engine_version="2.6.0",
    key_version=None,                            # None -> version active
)
# rec = {"encrypted_blob": "<b64>", "crypto_nonce": "<b64>", "key_version": "v1"}
```

E4 **stocke** `encrypted_blob`, `crypto_nonce`, `key_version` + métadonnées en
clair (`patient_id`, `modality`, `template_format`, `engine_version`, `status`).
**Jamais** le gabarit en clair, jamais d'image.

```python
template_bytes = crypto.decrypt_template(
    encrypted_blob=rec["encrypted_blob"], crypto_nonce=rec["crypto_nonce"],
    key_version=rec["key_version"], patient_id="PAT_001", modality="face",
    template_format="float32-l2-512-v1", engine_version="2.6.0",
)  # -> bytes ; DecryptionError si clé/nonce/AAD incohérents
```

L'AAD lie le chiffré à `patient_id|modality|template_format|engine_version|key_version` :
toute substitution en base fait échouer le déchiffrement.

## 3. Authentification (SEC-01) — login en deux étapes

| Méthode | Signature | Renvoie |
|---|---|---|
| `services.auth.start_login` | `(staff_id, password, *, ip=None, now=None)` | jeton **partiel** (`mfa=False`) |
| `services.auth.complete_login` | `(partial_token, code, *, ip=None, now=None)` | jeton **complet** (`mfa=True`) |
| `services.auth.authenticate` | `(token, *, now=None)` | `Actor` (vérifie signature, expiration, révocation, statut du compte) |
| `services.auth.revoke` | `(token, *, now=None)` | — |
| `services.auth.set_account_status` | `(admin: Actor, staff_id, status, *, now=None)` | — (admin, audité) |

Aucun jeton complet n'est émis avant un TOTP valide. Le statut `active/suspended`
est revérifié **à chaque requête** dans `authenticate`.

## 4. Dépendances FastAPI (SEC-02) — à composer sur chaque route protégée

```python
from backend.app.security.deps import SecurityDeps
from backend.app.security.rbac import Permission, Role
deps = SecurityDeps(services)
```

| Dépendance | Rôle |
|---|---|
| `deps.current_actor()` | acteur authentifié (jeton Bearer) |
| `deps.require_mfa()` | acteur authentifié **et** MFA satisfait |
| `deps.require_permission(Permission.X)` | MFA + permission RBAC (403 + audit sinon) |
| `deps.require_roles(Role.A, Role.B)` | MFA + rôle autorisé (403 + audit sinon) |
| `deps.anti_replay()` | valide `X-Request-Id` + `X-Timestamp` (SEC-06) |

Style recommandé (FastAPI moderne, sans `from __future__ import annotations`) :

```python
from typing import Annotated
from fastapi import Depends

@router.post("/emergencies/authorizations")
def create(body: AuthorizationRequest,
           actor: Annotated[Actor, Depends(deps.require_permission(Permission.AUTHORIZE_SEARCH))],
           _n: Annotated[None, Depends(deps.anti_replay())]):
    ...
```

## 5. Autorisation médicale (SEC-13) et accès résumé (SEC-14)

L’API intégrée exige un cas ouvert, l’agent actif qui l’a ouvert, un motif,
`identity_unknown=true`, `care_necessary=true` et un nouveau `code` TOTP du médecin.
Elle enregistre l’instant des deux attestations. Le service d’urgence refuse les
autorisations historiques sans ces preuves. Pour les routes et les limites
de conservation, consulter le [bilan de la branche](BILAN_1HOPITAL.md).

> **Portage (§3 du CHANGELOG_USECASE).** L'autorisation est désormais **liée** au
> dossier + **agent désigné** + **hôpital** + **finalité**, **expire à 10 min**,
> et sa consommation est **séparée** de sa vérification (une mauvaise qualité ne
> doit pas consommer). Le résumé n'accepte **plus** de décision du client : la
> décision et le `candidate_id` sont relus depuis la **provenance** de la
> recherche.

| Méthode | Signature | Renvoie |
|---|---|---|
| `authz.create_search_authorization` | `(doctor: Actor, case_id, medical_reason, *, agent_id, hospital_id, purpose=…, pending=False, attested=False, ttl=None, now=None)` | `authorization_id`. **`agent_id` et `hospital_id` obligatoires** (InputValidationError si vides) ; refuse si `agent_id == doctor.staff_id` |
| `authz.revoke_incomplete_authorizations` | `(*, now=None)` | nombre d'autorisations révoquées. Migration idempotente (audit) : révoque toute autorisation `pending`/`active` dont `agent_id` ou `hospital_id` est NULL. Appelée par `SecurityServices.build` |
| `authz.verify_search_authorization` | `(case_id, authorization_id, agent: Actor, *, now=None)` | `Row` — **lecture seule, ne consomme pas** (contrôle qualité possible après) |
| `authz.consume_search_authorization` | `(case_id, authorization_id, agent: Actor, *, now=None)` | `Row` — **consommation atomique** (usage unique) |
| `authz.require_search_authorization` | `(case_id, authorization_id, agent: Actor, *, now=None)` | compat : verify **puis** consume |
| `authz.record_search_result` | `(agent: Actor, case_id, *, authorization_id, candidate_id, decision, candidate_consent, now=None)` | — (provenance du résultat) |
| `authz.request_summary_access` | `(doctor: Actor, case_id, candidate_id, *, reason, ttl=None, now=None)` | `grant_id` — **relit** décision/candidat depuis la provenance, **sans** confiance au client |
| `authz.can_read_summary` | `(actor: Actor, case_id, candidate_id, grant_id, *, now=None)` | `bool` |

- `create_search_authorization` : médecin actif + MFA, justification non vide,
  **séparation autorise/capture** (refus si le médecin se désigne agent),
  statuts `pending|active|consumed|expired|revoked`.
- Flux d'urgence : **contrôle qualité** (projection BioHash) → `verify_…` →
  `consume_…` **atomique** → moteur. Une capture rejetée **ne consomme pas**.
- `request_summary_access` : le serveur vérifie que le candidat **provient de ce
  dossier** et a **consenti** ; il refuse sinon (`SUMMARY_ACCESS_DENIED`).
  Seconde décision distincte ; ne confirme jamais l'identité.

## 6. Audit (SEC-07/08)

```python
services.audit.record(action, *, actor, role, outcome,
                      object_ref=None, reason_code=None, case_id=None, authorization_id=None) -> int
services.audit.verify_audit_chain() -> bool
services.audit.read_events(reader_role) -> list[dict]   # rôle auditeur uniquement
```

Aucun champ libre : impossible d'y mettre une image, un gabarit, une clé, un mot
de passe ou une donnée médicale. Chaînage HMAC-SHA256 (altération/suppression
détectées).

## 7. Anti-rejeu (SEC-06)

En-têtes requis sur les opérations sensibles : `X-Request-Id` (nonce unique) et
`X-Timestamp` (epoch secondes, tolérance ± `timestamp_skew_seconds`). Nonce
stocké **haché** et consommé une fois (`REPLAY_DETECTED` sinon).

## 8. Recherche autorisée — brique d'orchestration (pour `POST /emergencies/search`)

```python
from backend.app.security.access import run_authorized_search

result = run_authorized_search(
    services, agent=actor,                       # Actor agent des urgences (MFA)
    case_id=..., gallery_id=..., authorization_id=...,
    nonce=request.headers["X-Request-Id"], timestamp=float(request.headers["X-Timestamp"]),
    encrypted_records=[...],                      # références chiffrées d'E4 (galerie pertinente)
    engine_runner=mon_moteur_e3,                 # callable E4 qui lance E3 (injecté)
)
```

`engine_runner(*, active_references, case_id, gallery_id, authorization_id) -> dict`
reçoit **uniquement les références actives déchiffrées** (format d'entrée E3) et
renvoie la réponse minimale (`identity_status="unconfirmed"`).

### Ordre d'appel recommandé dans `POST /emergencies/search` (E4)

1. **Authentification** : `deps.current_actor()` → `authenticate` (session valide, compte actif).
2. **RBAC** : `deps.require_permission(Permission.SEARCH_1N)` (agent des urgences) + MFA.
3. **Anti-rejeu** : `X-Request-Id` / `X-Timestamp` (fait dans `run_authorized_search`).
4. **Autorisation médecin** : `require_search_authorization` (consommée) — **avant le moteur**.
5. **Références actives** : déchiffrement transitoire (`decrypt_active_references`).
6. **Moteur E3** : extraction + comparaison + fusion + décision.
7. **Audit** : `search_performed` (score/décision/raison, **sans biométrie**).

`run_authorized_search` enchaîne les étapes 3→7. Si l'étape 4 refuse, le moteur
n'est **jamais** appelé (prouvé par le test `test_recherche_sans_autorisation_moteur_jamais_appele`).

## 9. Codes d'erreur et statuts HTTP

| Code | HTTP | Quand |
|---|---|---|
| `UNAUTHORIZED` | 401 | identifiants/session invalides (message générique) |
| `MFA_REQUIRED` | 401 | second facteur requis |
| `ACCOUNT_LOCKED` | 429 | trop de tentatives (compte/IP) |
| `FORBIDDEN` | 403 | rôle insuffisant (RBAC) |
| `SEARCH_NOT_AUTHORIZED` | 403 | aucune autorisation médicale valide |
| `AUTHORIZATION_EXPIRED` | 403 | autorisation expirée |
| `AUTHORIZATION_ALREADY_USED` | 409 | autorisation déjà consommée |
| `SUMMARY_ACCESS_DENIED` | 403 | accès résumé refusé (candidat ambigu / grant invalide) |
| `REPLAY_DETECTED` | 409 | nonce rejoué ou horodatage hors fenêtre |
| `INVALID_LIFECYCLE_STATE` | 409 | état référence/compte incompatible |
| `INVALID_INPUT` | 422 | entrée mal formée (MIME, taille, champ obligatoire) |
| `DECRYPTION_FAILED` | 500 | intégrité/AAD invalide (message générique, pas d'oracle) |
| `NOT_FOUND` | 404 | objet inexistant |
| `SERVICE_UNAVAILABLE` | 503 | secrets/configuration manquants |

Corps de réponse : `{"schema_version": "1.0", "error": {"code": ..., "message": ...}}`.

## 10. Ce qu'E1/E4 doivent respecter

- Chiffrer **séparément** les gabarits visage et empreinte (modalités distinctes).
- Ne jamais stocker d'image brute ni de gabarit en clair ; ne jamais journaliser
  de biométrie, clé, secret ou donnée médicale.
- Dans l’API hôpital, appeler `check_capture` avant extraction. Après la qualité,
  revérifier le cas puis appeler `consume_search_authorization` avant la comparaison.
  Le raccourci historique `require_search_authorization` consomme immédiatement.
- Le frontend ne reçoit ni gabarit, ni photo, ni galerie complète ; un candidat
  reste `unconfirmed`.

## 11. BioHash et services métier (modules ajoutés)

Le portage implémente côté métier (hors E2, sans modifier `fusion/` ni l'extracteur
`biometrics/face.py`) :

| Module | Rôle |
|---|---|
| `biohash/core.py` | `BioHashProjector.from_key` (projection aléatoire dérivée HKDF de la clé hôpital), `project` (binarisation par signe), `hamming_similarity` |
| `biohash/config.py` | `load_hospital_key` (env `BIOHASH_HOSPITAL_KEY` ou `secrets/biohash_hospital.key`, **jamais** en base ni en code) |
| `biohash/search.py` | recherche 1:N **dans l'espace BioHash** (Hamming), références actives uniquement |
| `biometrics/fingerprint.py` | **FingerCode** (banc de filtres de Gabor), moteur empreinte E1 manquant |
| `enrollment/service.py` | consentement (opt-in/opt-out), qualité, projection BioHash, chiffrement, pseudonyme ; révocation **supprime le BioHash** |
| `emergency/service.py` | parcours d'urgence complet (ouverture → verify/consume → recherche BioHash → fusion → provenance → résumé) |

**Invariant** : la comparaison se fait toujours dans l'espace BioHash ; un BioHash
d'une clé n'est pas comparable à celui d'une autre. Le gabarit brut est **projeté
puis effacé** ; seul le BioHash **chiffré** est conservé.
