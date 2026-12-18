# Données d'évaluation — où déposer les fichiers

> **Aucune donnée biométrique n'est versionnée dans Git.** Ce dossier est ignoré
> (`.gitignore`), sauf ce `README.md`. Ne commitez **jamais** d'images LFW/FVC,
> ni le manifeste généré. On n'invente aucune donnée (cahier des charges §5, §7).

L'évaluation (§5) utilise des **identités chimériques** = visage **LFW** +
empreinte **FVC2002**, chacune clairement étiquetée `chimeric`.

## 1. LFW (visages) — téléchargement automatique

Récupéré automatiquement par `scripts/prepare_data.py` via
`sklearn.datasets.fetch_lfw_people` (cache dans `~/scikit_learn_data`).

- Source : Labeled Faces in the Wild, University of Massachusetts.
- Usage : **recherche**. Citer/attribuer LFW dans le rapport.
- Rien à déposer ici manuellement.

## 2. FVC2002 (empreintes) — échantillons « B » publics

**Source officielle :** FVC2002, Biometric System Lab (BioLab), Université de
Bologne — page de téléchargement <http://bias.csr.unibo.it/fvc2002/download.asp>,
fichiers sous <http://bias.csr.unibo.it/fvc2002/Downloads/>.

**Nature « échantillon B ».** Seuls les **sets « B »** sont en libre accès :
**fingers 101 à 110 (10 doigts) × 8 impressions = 80 images par base**. Les sets
« A » (100 doigts, le vrai benchmark) **ne sont pas** en libre accès. Ne pas
chercher d'autre source non officielle.

**Capteurs (différents selon la base — page officielle « databases ») :**

| Base | Capteur / technologie | Taille image | Résolution |
|---|---|---|---|
| DB1 | optique — Identix *TouchView II* | 388×374 | 500 dpi |
| DB2 | optique — Biometrika *FX2000* | 296×560 | 569 dpi |
| DB3 | capacitif — Precise Biometrics *100 SC* | 300×300 | 500 dpi |
| DB4 | **synthétique** — *SFinGe v2.51* | 288×384 | ~500 dpi |

**Arborescence attendue** (noms réels des archives, déjà en place après
téléchargement) :

```
data/FVC2002/DB1_B/101_1.tif   (doigt 101, impression 1)
data/FVC2002/DB1_B/101_2.tif
data/FVC2002/DB2_B/101_1.tif
data/FVC2002/DB3_B/...
data/FVC2002/DB4_B/...
```

- Nommage : `<doigt>_<impression>.tif` (10 doigts `101..110`, 8 impressions).
- Téléchargement (B seulement) :
  ```bash
  curl -O http://bias.csr.unibo.it/fvc2002/Downloads/DB1_B.zip   # et DB2_B, DB3_B, DB4_B
  ```
- **Licence / conditions d'usage :** la page officielle n'indique **aucune
  licence explicite** ; elle porte seulement la mention de copyright
  **« © 2001-2002 BioLab - University of Bologna »** et précise que le set B a été
  « made available to the participants to allow parameter tuning ». Contact :
  `fvc@unibo.it`. **À citer dans le rapport** : FVC2002 (Maio, Maltoni, Cappelli,
  Wayman, Jain, *ICPR 2002*).

## 3. Yale Faces — test rapide uniquement

Facultatif, **jamais** l'évaluation principale : simple vérification visuelle du
pipeline. Déposez sous `data/Yale/` si vous l'utilisez.

## 4. Construire le manifeste puis évaluer

```bash
# 1) construit data/chimeric_manifest.json (annonce ce qui manque, sans rien inventer)
python scripts/prepare_data.py --seed 42                 # plan principal : DB1_B + DB2_B
python scripts/prepare_data.py --seed 42 --plan secondaire   # 4 bases (capteurs hétérogènes)

# 2) extrait les features, lance les expériences, écrit docs/results/
python evaluation/run_usecase_eval.py --seed 42 --n-bits 256
```

On n'impose **jamais** 100 identités : la galerie suit le nombre de doigts
réellement présents (≈ 10 par base). `--faces` / `--fingers` plafonnent sans
gonfler. L'étape 2 nécessite en plus `torch` + `facenet-pytorch` (extraction
visage FaceNet, **Python 3.12** pour `torch==2.2.2`). Sans eux, le script écrit un
**scaffold « à mesurer »** et explique ce qui manque, sans produire de chiffre
inventé.

## Protocole (rappel §5)

- **Plan principal** : DB1_B + DB2_B (capteurs optiques), ≈ 20 identités chimériques.
- **Plan secondaire** (séparé) : les 4 bases, ≈ 40 identités — **capteurs
  hétérogènes, DB4 synthétique**, résultats purement indicatifs.
- 2 captures/identité pour l'enrôlement (`--enroll`), le reste en requêtes.
- ≈ 6 identités **non enrôlées** (`--non-enrolled`, 5 à 10) → cas « non concluant ».
- Impostors croisés (visage X / empreinte Y) → cas « désaccord ».
- Mode dégradé + requêtes dégradées (étiquetées).
- Graine, **taille de galerie réelle** et **intervalles bootstrap** (EER, rang-1)
  reportés dans `docs/results/usecase_metrics.csv`. Avertissement systématique :
  « galerie de N identités : résultats indicatifs, intervalles larges ».
