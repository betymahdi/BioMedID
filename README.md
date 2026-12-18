# BioMedID — identification biométrique d'urgence (un seul hôpital)

Prototype académique (ENSET Mohammedia). **Cas d'usage** : un patient arrive aux
urgences **inconscient et sans papiers** ; pour accélérer l'accès à ses **alertes
vitales**, l'hôpital le rapproche — **sans jamais y conditionner les soins** — des
**patients déjà enrôlés volontairement du même hôpital**, par une recherche
biométrique **1:N** (visage + empreinte).

Le système ne « reconnaît » jamais de façon certaine : il renvoie toujours une
proposition **non confirmée** parmi quatre issues — *candidat non confirmé*,
*non concluant*, *désaccord*, *ambigu*. La **décision** revient au **médecin**,
distinct de l'agent qui réalise la **capture**.

> Rapport complet : **`docs/rapport.md`** (et `docs/rapport.pdf`). Journal du
> portage : **`docs/CHANGELOG_USECASE.md`**. Données fictives / simulation.

## Points clés

- **BioHash révocable** : les gabarits bruts ne sont **jamais stockés** ; on
  conserve une projection aléatoire binarisée dérivée d'une **clé propre à
  l'hôpital** (hors base et hors code), **chiffrée** AES-256-GCM. Un BioHash
  d'une clé n'est **pas comparable** à celui d'une autre.
- **Séparation des pouvoirs** : le compte qui **autorise** (médecin) ≠ le compte
  qui **capture** (agent). Autorisation liée au dossier/agent/hôpital/finalité,
  **expiration 10 min**, **usage unique**, **consommée atomiquement** à la
  première recherche réellement exécutée.
- **Mode dégradé** si une modalité manque (seuil plus strict, raison notée).
- **Alternative non biométrique** toujours disponible : identité temporaire +
  saisie manuelle par le médecin.

## Architecture

```
frontend/ (une page par rôle)  →  backend/app/api (FastAPI)
backend/app/
  security/    E2 : auth Argon2id + MFA TOTP, RBAC, anti-rejeu, audit chaîné, crypto
  biohash/     projection (clé hôpital) + comparaison Hamming + chiffrement
  biometrics/  face.py (FaceNet), fingerprint.py (FingerCode/Gabor)
  enrollment/  consentement, qualité, BioHash, pseudonyme
  emergency/   parcours d'urgence complet (ouverture → autorisation → capture → 1:N → fusion → résumé)
  fusion/      E3 : décision score-level (toujours « non confirmé »)
  db/          SQLite (SQLAlchemy) : BioHash chiffrés, jamais de brut
```

## Lancer la démo sur Mac

Voir le [bilan du rapport et le parcours des cinq rôles](docs/BILAN_1HOPITAL.md).
Les documents historiques du portage restent disponibles. Les contrats actuels de
la démo sont exposés par FastAPI dans `/docs`.

Utiliser Python 3.12 et, pour le parcours complet, un environnement compatible
avec Torch 2.2.2. Depuis la racine du dépôt, pour une première installation vierge, lancer

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-demo.txt
python -m scripts.demo --init
python -m scripts.demo
```

Pour les démarrages suivants, lancer uniquement `.venv/bin/python -m scripts.demo`.
Ouvrir [BioMed-ID](http://127.0.0.1:8001). Le serveur reste sur la boucle locale.
Les comptes fictifs et les secrets TOTP sont dans `secrets/demo_staff_credentials.txt`.
Les quatre clés du projet sont dans `.env`. Garder ces fichiers privés.
L’initialisation refuse de réécrire une base ou des clés existantes.

L’installation réduite avec `requirements.txt` suffit pour le parcours empreinte.
FaceNet nécessite les dépendances E3 et les poids VGGFace2. Le premier chargement
peut télécharger les poids s’ils sont absents du cache Torch. Sur le Mac de test,
le cache local se trouve dans `.venv/torch`. Pour réutiliser des bases existantes,
conserver leurs clés et chemins et suivre le [guide de migration](docs/BILAN_1HOPITAL.md#reprise-des-données).

## Vérification

Depuis l’environnement complet, préparer le navigateur de test avec
`python -m playwright install chromium` ou définir `BIOMED_CHROME` avec le chemin
de son exécutable local. Exemple pour Chrome sur macOS

```bash
export BIOMED_CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
export OMP_NUM_THREADS=2
if [ -d .venv/torch ]; then export TORCH_HOME="$PWD/.venv/torch"; fi
python -m pytest -q --cov=backend/app/security --cov=backend/app/emergency --cov=backend/app/biohash
python -m ruff check backend/app/{security,biohash,enrollment,emergency,api,db} evaluation/{run_usecase_eval.py,usecase}
python -m bandit -r backend/app/{security,biohash,enrollment,emergency,api,db}
```

Le test navigateur utilise une empreinte artificielle. Pour ajouter le visage,
définir `BIOMED_SYNTHETIC_PNG` avec le chemin d’un portrait fictif de face puis
lancer `python -m pytest -q frontend/tests`. Chaque test crée ses bases isolées.

## Données et évaluation

Données **réelles** (jamais inventées, jamais commitées) : **LFW** (visage,
auto) + **FVC2002 DB1/DB2** (empreinte, dépôt manuel). Voir **`data/README.md`**.

```bash
python scripts/prepare_data.py --faces 100 --seed 42        # manifeste chimérique
python evaluation/run_usecase_eval.py --seed 42 --n-bits 256 # -> docs/results/
```

Les métriques réelles exigent les deux jeux autorisés et le moteur visage. En leur absence, le script préserve les résultats existants. Voir le [protocole](docs/results/README.md).

## Honnêteté / limites

- TLS à assurer par l'infrastructure (localhost en démo) ; **pas d'anti-spoofing**.
- Jeux **chimériques** + petite galerie ⇒ EER et fusion **optimistes**.
- Point légal le plus faible : capture d'une personne **non enrôlée** (voir
  rapport §11). Toute proposition reste **« identité non confirmée »**.

Voir `docs/SECURITE_E2.md` (menaces/preuves) et `docs/CONTRATS_SECURITE.md`
(intégration).
