# BioMedID
BioMed-ID : prototype académique (ENSET Mohammedia) d'identification biométrique multimodale (visage + empreinte) pour les urgences médicales. Fusion de scores, MFA/TOTP, RBAC, chiffrement AES-GCM, anti-rejeu et audit. FastAPI + SQLite. Données fictives, projet de simulation.

## Sécurité : installation et tests (partie E2)

La couche sécurité (cryptographie, contrôle d'accès, audit) vit dans
`backend/app/security/`. Voir `docs/CONTRATS_SECURITE.md` (intégration par E4) et
`docs/SECURITE_E2.md` (menaces, preuves, limites).

### Installation

```bash
python -m pip install -r requirements-e2.txt
```

### Secrets (jamais dans Git)

Copier `.env.example` en `.env` et générer des secrets réels :

```bash
python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"  # APP_MASTER_KEY, AUDIT_HMAC_KEY, SESSION_SECRET
```

Créer 5 comptes de démo (identifiants affichés une fois, écrits dans `secrets/`, ignoré par Git) :

```bash
python scripts/seed_demo_staff.py
```

### Tests et contrôles qualité

```bash
# Tests (preuves) de la partie sécurité
python -m pytest backend/tests/security/ -q

# Couverture (objectif >= 90 % sur backend/app/security)
python -m pytest backend/tests/security/ --cov=backend/app/security --cov-report=term-missing

# Lint et analyse statique de sécurité
python -m ruff check backend/app/security backend/tests/security
python -m bandit -r backend/app/security scripts/seed_demo_staff.py

# Vérifier qu'aucun secret réel n'est suivi par Git (hors exemples et docs)
git grep -nIE "(APP_MASTER_KEY|SESSION_SECRET|AUDIT_HMAC_KEY)=[A-Za-z0-9+/]{16}" -- ':!*.md' ':!.env.example'
```

> Honnêteté : TLS est à assurer par l'infrastructure (mode localhost pour la
> démo) ; pas d'anti-spoofing (PAD) ; une proposition biométrique reste toujours
> « identité non confirmée ». Détails dans `docs/SECURITE_E2.md`.
