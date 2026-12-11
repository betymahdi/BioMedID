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
app.include_router(build_security_router(services))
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

| Méthode | Signature | Renvoie |
|---|---|---|
| `services.authz.create_search_authorization` | `(doctor: Actor, case_id, medical_reason, *, ttl=None, now=None)` | `authorization_id` |
| `services.authz.require_search_authorization` | `(case_id, authorization_id, agent: Actor, *, now=None)` | `Row` (consomme, usage unique atomique) |
| `services.authz.request_summary_access` | `(doctor: Actor, case_id, candidate_id, *, decision, reason, ttl=None, now=None)` | `grant_id` |
| `services.authz.can_read_summary` | `(actor: Actor, case_id, candidate_id, grant_id, *, now=None)` | `bool` |

- `create_search_authorization` : médecin actif + MFA, justification non vide,
  expiration courte, statut `active`.
- `require_search_authorization` : **consommation atomique** (`UPDATE … WHERE
  status='active' …` + `rowcount==1`), vérifiée **avant toute extraction**.
- `request_summary_access` : exige `decision == "candidate"` (candidat non
  ambigu). Seconde décision distincte ; ne confirme jamais l'identité.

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
- Toujours appeler `require_search_authorization` **avant** le moteur.
- Le frontend ne reçoit ni gabarit, ni photo, ni galerie complète ; un candidat
  reste `unconfirmed`.
