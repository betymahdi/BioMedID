# BioMed-ID — Identification biométrique d'urgence pour un hôpital

**Cas d'usage : patient inconscient, sans papiers, recherche 1:N dans la galerie
consentante d'un seul hôpital.**

Prototype académique. Projet de biométrie et sécurité. Version portée depuis la
base « BioMed-ID / sécurité ».

---

## 1. Résumé

Un patient arrive aux urgences **inconscient et sans papiers**. Pour accélérer
l'accès à ses **alertes vitales** (allergies, traitements critiques), l'hôpital
propose — **sans jamais y conditionner les soins** — de le rapprocher des
**patients déjà enrôlés volontairement** du **même hôpital**, par une recherche
biométrique **1:N** (visage + empreinte).

Le système ne « reconnaît » jamais quelqu'un de façon certaine : il renvoie
toujours une proposition **non confirmée**, parmi quatre issues contrôlées :
**candidat non confirmé**, **non concluant**, **désaccord**, **ambigu**. La
décision finale appartient au **médecin**, distinct de l'agent qui réalise la
capture.

Les gabarits biométriques bruts ne sont **jamais stockés** : on conserve des
**BioHash** (projection aléatoire dérivée d'une **clé secrète propre à
l'hôpital**, puis binarisation), **chiffrés au repos** (AES-256-GCM). Un BioHash
produit avec une clé n'est **pas comparable** à celui d'une autre clé :
révocable, non ré-identifiable hors de l'hôpital.

L'évaluation a été **réellement mesurée** (Python 3.12, FaceNet, FVC2002 « B » +
LFW, graine 42, galerie de 14 identités chimériques) : sous clé légitime le
BioHash préserve la reconnaissance (visage rang-1 = 1,00), une mauvaise clé
l'effondre (rang-1 ≈ 0), la fusion est forte (rang-1 ≈ 0,98). Résultats
**indicatifs** (petite galerie chimérique) et présentés **avec intervalles
bootstrap** ; aucun chiffre inventé (§10).

---

## 2. Contexte et problème

Aux urgences, l'absence d'identité fiable d'un patient inconscient retarde la
connaissance d'informations **vitales** : allergies médicamenteuses, traitement
anticoagulant, pathologie chronique. Les papiers peuvent manquer ; l'entourage
être absent.

**Problème.** Peut-on aider le médecin à retrouver **rapidement** le dossier d'un
patient **déjà connu de l'hôpital**, sans jamais faire dépendre les soins d'une
machine, et en respectant strictement le consentement et la vie privée ?

**Parti pris.** Le système est une **aide**, pas une autorité. Il ne décide pas
de l'identité ; il **propose**. Toute proposition est **non confirmée** et doit
être validée humainement. En l'absence de correspondance, le patient reçoit une
**identité temporaire** et les soins se poursuivent normalement.

---

## 3. Périmètre

### 3.1 Ce qui est dans le périmètre

- **Un seul hôpital fictif** d'une grande ville marocaine.
- **Recherche 1:N** : une capture d'urgence comparée à la **galerie** des
  patients **enrôlés volontairement** de **ce** hôpital.
- Deux modalités : **visage** (FaceNet) et **empreinte** (FingerCode), **fusion**
  au niveau des scores.
- Quatre issues possibles, jamais une « identité certaine ».

### 3.2 Pourquoi 1:N (et pas 1:1)

En 1:1, il faudrait déjà **savoir** qui est le patient pour vérifier — précisément
ce qui manque ici. Le besoin réel est **identificatoire** : retrouver un dossier
parmi N. Le 1:1 (vérification) est renvoyé en **perspective** (§12).

### 3.3 Pourquoi un seul hôpital

- **Juridiquement** plus simple : un seul responsable de traitement, une seule
  base de consentements, une **clé BioHash** unique.
- **Techniquement** : pas de partage de gabarits entre entités, donc pas de
  ré-identification inter-établissements (unlinkability par construction).
- Le champ `hospital_id` **existe** partout dans le modèle, mais le
  multi-hôpital n'est **pas implémenté** : c'est une perspective (§12).

---

## 4. Acteurs et séparation des rôles

| Rôle | Fait quoi | Ne peut pas |
|---|---|---|
| **Agent d'enrôlement** | Recueille le consentement, capture, crée les références | Autoriser une recherche d'urgence ; administrer les comptes |
| **Agent des urgences** | Réalise la **capture** du patient inconscient | Autoriser lui-même la recherche |
| **Médecin** | **Autorise** la recherche (décision 1) ; décide de l'accès au résumé (décision 2) | Capturer et s'auto-désigner comme agent |
| **Administrateur** | Gère les comptes et le cycle de vie des références | Enrôler des patients |
| **Auditeur** | Lit le journal d'audit (expurgé) | Modifier quoi que ce soit |

**Principe clé (séparation des pouvoirs).** Le compte qui **autorise** (médecin)
est **différent** du compte qui **capture** (agent). Le système **refuse** qu'un
médecin se désigne lui-même comme agent de capture.

---

## 5. Le cas d'usage en deux phases

### 5.1 Phase A — Enrôlement volontaire

1. Après vérification d'identité et remise de la **notice**, le patient donne
   **trois consentements distincts** (opt-in), chacun **révocable** (opt-out) :
   - **`biometric_enrollment`** : stockage des BioHash ;
   - **`emergency_identification`** : réutilisation en recherche 1:N d'urgence ;
   - **`medical_summary`** : accès au résumé minimal en cas d'urgence.
   Un accord d'urgence refusé **exclut** le patient de la galerie ; un résumé
   refusé autorise la recherche mais **bloque** la lecture du résumé.
2. L'agent d'enrôlement capture visage et/ou empreinte, contrôle la **qualité**.
3. Les features sont projetées en **BioHash** (clé hôpital), **chiffrées**, puis
   stockées sous **pseudonyme**. La **capture brute est effacée**.
4. Les **alertes vitales** minimales sont enregistrées séparément.

### 5.2 Phase B — Urgence

1. **Ouverture du dossier** d'urgence par l'agent des urgences. L'**identifiant
   du dossier est généré par le serveur** et affiché en lecture seule : l'agent
   ne le saisit jamais. L'agent saisit un **motif d'ouverture** (texte court
   obligatoire) et l'**heure d'arrivée** du patient (défaut = maintenant,
   modifiable, **jamais dans le futur**). À l'ouverture, le serveur crée
   **automatiquement** une **demande d'autorisation** en statut `pending`,
   **liée** au dossier, à l'**agent demandeur** et à l'**hôpital**.
   L'**identifiant d'autorisation n'est jamais affiché ni saisi** par un
   utilisateur (fin du copier-coller d'un code `AUTH_…`). Captures désactivées.
2. **Décision 1 — Autorisation médecin** : le médecin voit, dans sa boîte
   « À autoriser », les demandes `pending` de **son hôpital** (dossier, heure
   d'arrivée, agent **et motif de l'agent**), **rafraîchies automatiquement
   toutes les 3 s** (sondage périodique, pas de WebSocket). Il choisit une
   demande, confirme ou refuse, peut ajouter des **précisions** dans un champ
   **séparé** (le motif de l'agent n'est **jamais écrasé** : les deux textes sont
   conservés), coche **deux attestations** (nécessité vitale **et** patient
   inconscient sans document) et saisit un **code TOTP frais** (distinct de celui
   de la connexion). L'autorisation activée reste **liée** au dossier, à
   l'**agent qui a ouvert le cas**, à l'**hôpital** et à la **finalité**
   (`agent_id`/`hospital_id` **obligatoires**, jamais NULL) ; elle **expire à
   10 min** et est **à usage unique**. Un médecin d'un autre hôpital ne voit ni
   n'approuve rien.
3. **Déblocage automatique** : l'écran de l'agent **interroge le statut du
   dossier toutes les 3 s**. Dès que l'autorisation passe **`active`**, la
   capture et la recherche se **débloquent seules, sans aucune saisie de code**,
   et l'écran affiche le **temps restant**. Si la demande est **refusée** ou
   **expirée**, l'agent le voit clairement et l'**alternative non biométrique**
   est proposée. **Capture** par l'agent (mode **dégradé** si une modalité
   manque : **seuil plus strict** et **raison obligatoire** ; une capture exige
   un motif, deux activent la fusion).
4. **Recherche 1:N** → **fusion** → **issue**.
5. **Décision 2 — Résumé minimal** : le médecin, et lui seul, décide d'accéder
   aux **alertes vitales** du candidat. Le serveur ne fait **pas** confiance au
   client : il relit la décision et le `candidate_id` depuis la **provenance**
   de la recherche, revérifie le **consentement au résumé** du candidat (et son
   **éligibilité** : patient actif, hôpital, référence active), et ne renvoie que
   les alertes vitales.
6. **Information du patient** à son réveil ; **droit d'opposition** (l'opposition
   bloque le cas concerné).
7. **Poursuivre sans biométrie** : à tout moment, le médecin peut **fermer la
   recherche biométrique** du dossier (bouton unique). Les soins continuent
   selon la **procédure habituelle de l'hôpital** ; la décision est auditée et
   aucun résumé n'est ouvert. La saisie manuelle d'une identité temporaire relève
   de cette procédure habituelle, **hors prototype**. (Une identité temporaire
   reste créée **automatiquement** quand la recherche 1:N est non concluante.)

**Durées (simulation, à valider — cf. `docs/BILAN_1HOPITAL.md`) :** autorisation
de recherche **10 min max, une seule comparaison** ; droit de lecture du résumé
**10 min** (lié au cas, candidat, résultat et médecin) ; résultat accessible
**24 h max** puis masqué ; purge hors ligne via `python -m scripts.purge_results`
(`--apply` pour effacer), qui conserve oppositions, dossiers, consentements et
chaîne d'audit. La durée de 24 h est une **hypothèse locale** à faire valider.

### 5.3 Exemple fil rouge

> Mme A. (enrôlée il y a 6 mois, allergique à la pénicilline) arrive
> inconsciente. L'agent C. ouvre le dossier `CASE_042` (heure d'arrivée
> enregistrée) : une **demande** part aussitôt vers la boîte « À autoriser » du
> médecin. Le D<sup>r</sup> B. la voit apparaître (rafraîchissement 3 s),
> atteste la nécessité vitale et valide par **TOTP frais** : l'autorisation,
> liée à l'agent C., devient active (10 min). L'écran de C. **se débloque seul,
> sans code à recopier** ; il capture l'empreinte (visage impossible, trauma
> facial) → **mode dégradé**. La recherche 1:N renvoie **« candidat non
> confirmé »** : `PSEUDO_137`, score au-dessus du seuil dégradé. Le D<sup>r</sup> B.
> prend la **décision 2** : le serveur vérifie que `PSEUDO_137` provient bien de
> `CASE_042` et a consenti, puis renvoie « allergie pénicilline ». Le médecin
> **adapte** l'antibiothérapie — tout en traitant Mme A. comme une patiente dont
> l'identité **reste non confirmée**.

### 5.4 Table des échecs contrôlés

| Situation | Issue rendue | Conséquence |
|---|---|---|
| Patient enrôlé, forte correspondance | **candidat non confirmé** | Médecin peut demander le résumé (décision 2) |
| Personne **non enrôlée** | **non concluant** | Identité temporaire, soins normaux |
| Visage pointe A, empreinte pointe B | **désaccord** | Aucun candidat retenu |
| Deux candidats trop proches | **ambigu** | Aucun candidat retenu |
| Capture de **mauvaise qualité** | rejet qualité | **N'épuise pas** l'autorisation ; recapture possible |
| Autorisation expirée / déjà consommée | refus | Nouvelle autorisation requise |
| Médecin = agent de capture | refus | Séparation des rôles |

---

## 6. Pourquoi la biométrie — et ses alternatives

**Pourquoi.** Un patient inconscient ne peut ni parler, ni présenter de carte, ni
saisir un code. Le visage et l'empreinte sont **disponibles sur le corps** et ne
dépendent pas de la coopération.

**Limites assumées.** La biométrie n'est pas un secret : on ne peut pas la
« changer ». D'où le **BioHash révocable** (on révoque la **représentation**, pas
le doigt) et le refus de stocker des gabarits bruts.

**Alternatives non biométriques, toujours disponibles :**

- **Identité temporaire** + saisie manuelle par le médecin (implémentée).
- Bracelet/QR patient, recoupement avec l'état civil, entourage — **hors
  périmètre** mais cités comme recours.

Le système biométrique **n'est jamais** un prérequis au soin.

---

## 7. Architecture, BioHash et fusion

### 7.1 Vue d'ensemble

```
Frontend (une page par rôle)  →  API FastAPI  →  Services
   login + MFA, en-têtes anti-rejeu              ├─ security/ (E2) : auth, RBAC, audit, crypto
                                                 ├─ biohash/       : projection + comparaison
                                                 ├─ biometrics/    : face (FaceNet), fingerprint (FingerCode)
                                                 ├─ enrollment/    : consentement, BioHash, chiffrement
                                                 ├─ emergency/     : parcours d'urgence complet
                                                 └─ fusion/ (E3)   : décision score-level
Stockage : SQLite (SQLAlchemy) — BioHash chiffrés, pseudonymes, jamais de brut.
Clé hôpital : hors base et hors code (variable d'env ou secrets/), jamais commitée.
```

### 7.2 BioHash (biométrie révocable)

- À partir d'une **clé secrète propre à l'hôpital**, on dérive (HKDF) un germe
  **par modalité**, qui fixe une **matrice de projection aléatoire**.
- Le vecteur de features (visage 512-d, empreinte 640-d) est projeté puis
  **binarisé par signe** → un code binaire (256 bits par défaut).
- La **comparaison se fait dans l'espace BioHash** (similarité de **Hamming**).
- **Propriété de sécurité** : un BioHash dérivé d'une clé **n'est pas
  comparable** à celui d'une autre clé. En cas de fuite de la base, les codes
  **sans la clé** ne permettent pas de ré-identifier ; la clé peut être
  **révoquée/renouvelée**.
- `face.search_gallery` (moteur E3) **n'est pas modifié** : la recherche BioHash
  est un **module séparé** (`biohash/search.py`) pour ne pas casser l'extracteur.

### 7.3 Chiffrement au repos

Les BioHash sont **chiffrés AES-256-GCM** (réutilisation de `security/crypto.py`,
dérivation HKDF, nonce par enregistrement). Les **gabarits bruts** ne sont
**jamais** stockés ; la **capture brute** est effacée après extraction.

### 7.4 Fusion

Fusion **au niveau des scores** (somme pondérée visage/empreinte) réutilisant le
moteur E3 **sans le modifier**. Garde-fous : si les deux modalités sont sous le
seuil → **non concluant** ; divergence des meilleurs candidats → **désaccord** ;
candidats trop proches → **ambigu**. La sortie est **toujours** « non
confirmée ».

---

## 8. Données et conformité (Maroc)

### 8.1 Données réelles utilisées

- **LFW** (visages) : téléchargement automatique (recherche), à **attribuer**.
- **FVC2002** (empreintes), cité : Maio, Maltoni, Cappelli, Wayman, Jain,
  *ICPR 2002*. **Seuls les échantillons « B » sont publics** (fingers 101–110,
  soit **10 doigts × 8 impressions** par base) ; les sets « A » (100 doigts) ne
  sont pas en libre accès. Capteurs **différents selon la base** : DB1 optique
  (Identix TouchView II), DB2 optique (Biometrika FX2000), DB3 capacitif (Precise
  Biometrics 100 SC), DB4 **synthétique** (SFinGe v2.51). La page officielle
  n'indique **aucune licence explicite**, seulement « © 2001-2002 BioLab -
  University of Bologna » (voir `data/README.md`).
- **Identités chimériques** = visage LFW (≥ 4 images/personne) + doigt FVC2002,
  **étiquetées `chimeric`** partout, appariement tracé dans le manifeste (graine 42).
  **Plan principal** : DB1_B + DB2_B (optique, ≈ 20 identités) ; **plan secondaire**
  séparé : 4 bases (≈ 40, capteurs hétérogènes). 2 captures/identité à l'enrôlement,
  le reste en requêtes ; ≈ 6 identités **non enrôlées** ; impostors croisés ;
  requêtes dégradées.
- **Aucune donnée n'est fabriquée.** Les images ne sont **jamais** commitées
  (`data/` ignoré par Git sauf `data/README.md`).

### 8.2 Cadre marocain (à valider avec l'encadrant / la CNDP)

Le traitement relève de la **loi 09-08** relative à la protection des données à
caractère personnel et du contrôle de la **CNDP**.

- **Données sensibles** : la biométrie et les données de **santé** sont des
  catégories **sensibles** → exigences renforcées (consentement, finalité,
  minimisation, sécurité, durée limitée).
- **Base légale** :
  - Enrôlement → **consentement explicite** et révocable.
  - Urgence sur patient inconscient → **intérêt vital** de la personne, à
    articuler avec la doctrine CNDP (autorisation préalable probable pour un
    traitement biométrique de santé).
- **AIPD** (analyse d'impact) : **nécessaire** vu la sensibilité ; à formaliser.
- **Durées de conservation** : à définir et justifier (enrôlement vs trace
  d'urgence vs audit).

**Tableau à valider avec l'encadrant :**

| Donnée | Catégorie | Localisation | Durée (proposition) |
|---|---|---|---|
| BioHash visage/empreinte | Sensible (biométrie) | Base hôpital, **chiffré** | À valider (ex. durée du suivi) |
| Alertes vitales | Sensible (santé) | Base hôpital | À valider |
| Consentement | Personnel | Base hôpital | Durée du traitement + preuve |
| Journal d'audit | Personnel (pseudonymisé) | Base hôpital | À valider (traçabilité) |
| Clé BioHash | Secret | **Hors base, hors code** | Rotation à définir |
| Capture brute | Sensible | **Non stockée (effacée)** | — |

*Ces catégories, localisations et durées sont des **propositions** à faire
valider.*

---

## 9. Sécurité

### 9.1 Fonctions réutilisées (E2, inchangées)

Authentification **Argon2id** + **MFA TOTP** ; **RBAC** deny-by-default ;
**anti-rejeu** (nonce + horodatage) ; **audit chaîné** (HMAC) ; **crypto**
AES-256-GCM + HKDF ; gestion d'erreurs sans fuite.

### 9.2 Corrections E2 apportées (avec tests de non-régression)

- Autorisation de recherche **liée** (dossier + agent + hôpital + finalité),
  **expiration 10 min**, **usage unique**, statuts
  `pending/active/consumed/expired/revoked`.
- **Défense en profondeur** (intégration finale) : `agent_id` et `hospital_id`
  **obligatoires** (plus de « NULL = non restreint ») ; toute autorisation au
  liage incomplet est **refusée à l'usage** (auditée) et une **migration
  idempotente** révoque (audit) les autorisations héritées sans agent/hôpital.
- **Flux demande → approbation sans code exposé** (`feat/ux-autorisation`) : la
  demande `pending` est créée côté serveur à l'ouverture du dossier et liée à
  l'agent/hôpital ; l'**identifiant d'autorisation n'est jamais affiché ni saisi**
  (résolu côté serveur pour la recherche). L'approbation **atomique**
  (`WHERE status='pending'`) exige un **TOTP frais** et deux attestations ; une
  demande **déjà traitée n'est pas rejouable** (anti-rejeu). **Chaque transition**
  (demande, approbation, refus, expiration, consommation) est **auditée**, sans
  aucune donnée biométrique.
- Décision moteur 1:N **validée explicitement** (`candidate`/`inconclusive`
  seulement) avant d'enregistrer la provenance.
- **Consommation atomique** à la **première recherche réellement exécutée** ; une
  **mauvaise qualité ne consomme pas** l'autorisation.
- **Refus** qu'un même compte autorise **et** capture.
- **Résumé médical** : provenance vérifiée côté serveur (pas de confiance au
  client pour la décision ni le `candidate_id`), consentement vérifié, **alertes
  vitales uniquement**.
- Permission `MANAGE_REFERENCES` **scindée** : enrôlement (agent) vs
  administration (admin).
- Statuts d'identité `active/suspended/revoked` ; la **révocation supprime le
  BioHash**.

### 9.3 Menaces (STRIDE) et contre-mesures

| Menace | Exemple | Contre-mesure |
|---|---|---|
| **Spoofing** | Usurpation d'un compte | Argon2id + MFA TOTP, sessions |
| **Tampering** | Modifier un résultat/journal | Audit chaîné HMAC ; provenance serveur |
| **Repudiation** | Nier une recherche | Journal signé, autorisation tracée |
| **Information disclosure** | Fuite de gabarits | BioHash **sans brut** + chiffrement + clé hors base |
| **Denial of service** | Rejeu, flood | Anti-rejeu nonce+horodatage (hors périmètre : quotas) |
| **Elevation of privilege** | Agent s'auto-autorise | RBAC deny-by-default, séparation autorise/capture |
| **Linkabilité** | Croiser deux bases | BioHash par clé : codes incomparables sans la clé |

---

## 10. Évaluation

### 10.1 Protocole (§5)

Pour chaque modalité (**visage seul**, **empreinte seule**, **fusion**), avec et
**sans BioHash**, et pour trois scénarios de clé (**légitime**, **mauvaise
clé**, **clé compromise**) : **FAR, FRR, EER, rang-1, taux de rejet qualité**,
avec **graine (42)**, **taille de galerie réelle** et **intervalles de confiance
bootstrap** (percentile, graine fixée) pour l'EER et le rang-1. Sur une galerie
de ≈ 20 identités, **aucun chiffre n'est présenté sans son intervalle**. Sorties
CSV + figures dans `docs/results/`.

### 10.2 Résultats réels

Mesures **réelles** (Python 3.12, `torch==2.2.2` + `facenet-pytorch`, FVC2002
échantillons « B » + LFW), **graine 42**, **n_bits 256**, **galerie de 14
identités chimériques enrôlées + 6 non enrôlées** (plan principal DB1_B+DB2_B).
Intervalles = **bootstrap percentile 95 %** (graine fixée). Source :
`docs/results/usecase_metrics.csv` ; figures `eer_by_experiment.png` et
`rank1_by_experiment.png`.

> **Mise en garde.** Petite galerie (14 id.), **jeux chimériques** (visage LFW +
> doigt FVC accolés), échantillons FVC « B » (10 doigts/base), capteurs
> hétérogènes : **résultats indicatifs**, intervalles larges, **fusion
> probablement optimiste**. Ne pas extrapoler à l'opérationnel.

| Expérience | EER [IC 95 %] | rang-1 [IC 95 %] |
|---|---|---|
| visage — sans BioHash | **0,0004** [0,000–0,001] | **1,00** [1,00–1,00] |
| visage — BioHash, clé légitime | **0,0033** [0,000–0,005] | **1,00** [1,00–1,00] |
| visage — BioHash, **mauvaise clé** | **0,579** [0,499–0,655] | **0,019** [0,00–0,056] |
| empreinte — sans BioHash | **0,296** [0,241–0,377] | **0,357** [0,262–0,464] |
| empreinte — BioHash, clé légitime | **0,337** [0,270–0,402] | **0,333** [0,226–0,441] |
| empreinte — BioHash, **mauvaise clé** | **0,505** [0,436–0,556] | **0,083** [0,036–0,143] |
| fusion — sans BioHash | **0,021** [0,000–0,035] | **0,978** [0,935–1,00] |
| fusion — BioHash, clé légitime | **0,026** [0,005–0,066] | **0,978** [0,935–1,00] |
| fusion — BioHash, **mauvaise clé** | **0,574** [0,518–0,632] | **0,022** [0,00–0,065] |

Le scénario **clé compromise** reproduit exactement la clé légitime (**témoin**,
mêmes scores attendus) : EER et rang-1 identiques à la ligne « clé légitime » ;
il **ne simule aucune attaque**. Taux de rejet qualité : visage 0,158, empreinte 0,
fusion 0,093.

Ces métriques ne portent que sur les **captures acceptées par le contrôle
qualité** (visage : **15,8 % de rejets**) : les images difficiles sont donc
**exclues** du calcul. La galerie est minuscule (14 identités, ~46 requêtes
visage) : les intervalles du visage (1,00 [1,00–1,00]) sont **dégénérés**
(saturés) pour cette raison, pas le signe d'une fiabilité réelle.

**Lecture.** (1) Sous **clé légitime**, le BioHash **préserve** la discrimination
(visage EER ≈ 0,003 et rang-1 = 1,00, quasi identiques au sans-BioHash). (2) La
**mauvaise clé effondre** la reconnaissance (EER ≈ 0,5, rang-1 ≈ le hasard
1/14 ≈ 0,07) : cela **illustre** la **propriété de sécurité** (unlinkabilité/
révocabilité) sur données réelles — « illustre » et non « prouve », vu la taille
du jeu, et le scénario « clé compromise » reste un **témoin** sans attaque. (3)
La **fusion** (rang-1 0,978) **améliore fortement l'empreinte seule** (0,357)
mais **n'améliore pas le visage seul** (1,00) sur ce jeu. Explications : empreinte
faible (FingerCode simplifié, petite galerie, FVC « B »), **poids égaux 0,5/0,5
non optimisés**, et contrôle qualité qui **rejette 9,3 % des requêtes
fusionnées**. La fusion **n'a donc pas démontré de gain sur la meilleure
modalité**. Perspectives : **apprendre les poids sur un jeu de validation
séparé** et utiliser un **meilleur extracteur d'empreintes**.

### 10.3 Robustesse du harnais

Au-delà des mesures réelles ci-dessus, le **protocole** et les **calculs** de
métriques sont aussi validés par des tests sur vecteurs **synthétiques
étiquetés** (clé légitime qui discrimine, mauvaise clé qui effondre, fusion). La
**propriété de sécurité du BioHash** est ainsi **illustrée** à la fois sur jeu
synthétique contrôlé **et** sur données réelles (§10.2) — « illustrée » plutôt
que « prouvée », la galerie réelle étant trop petite pour une preuve statistique.
La **performance opérationnelle** (petite galerie chimérique) reste, elle, purement
indicative.

---

## 11. Limites honnêtes

- **Point légal le plus faible** : on capture la biométrie d'une personne
  **inconsciente et non enrôlée** avant de savoir qu'elle est « non concluante ».
  La capture brute est **immédiatement effacée** et aucun BioHash n'est conservé
  pour une non-correspondance, mais l'acte de capture lui-même doit être
  **encadré juridiquement** (intérêt vital, information a posteriori,
  opposition).
- **Confiance dans la clé hôpital** : toute la révocabilité/unlinkabilité repose
  sur le **secret** et la **bonne gestion** de cette clé.
- **FVC2002 — échantillons « B » seulement** : seuls **10 doigts** par base sont
  publics (les sets « A » de 100 doigts ne le sont pas). La galerie n'est donc que
  de **≈ 20 identités chimériques** (plan principal), les **capteurs diffèrent
  selon les bases** (DB4 **synthétique**), les **résultats sont indicatifs** et la
  **fusion est probablement optimiste**. D'où les **intervalles bootstrap** et
  l'avertissement systématique sur la taille de galerie.
- **Petite galerie** + **jeux chimériques** : l'EER et surtout la **fusion**
  sont **optimistes** ; ne pas extrapoler à l'opérationnel. Les métriques ne
  portent que sur les **captures acceptées** par le contrôle qualité (visage :
  **15,8 % de rejets**), donc les images difficiles sont **exclues** ; les
  intervalles du visage (1,00 [1,00–1,00]) sont **dégénérés** du fait de la
  petite galerie (~46 requêtes), pas une fiabilité réelle.
- **La fusion n'a pas démontré de gain sur la meilleure modalité** : elle
  améliore l'empreinte seule (rang-1 0,357 → 0,978) mais **pas** le visage seul
  (déjà 1,00). Causes : empreinte faible, **poids 0,5/0,5 non optimisés**,
  **9,3 %** de requêtes fusionnées rejetées en qualité. Perspective : apprendre
  les poids sur un **jeu de validation séparé** + meilleur extracteur d'empreintes.
- **Propriété de sécurité illustrée, non prouvée** : la mauvaise clé effondre la
  reconnaissance (EER ≈ 0,5, rang-1 ≈ hasard 1/14 ≈ 0,07), mais la galerie est
  trop petite pour une preuve statistique ; le scénario « clé compromise » est un
  **témoin** et ne simule aucune attaque.
- **FingerCode simplifié** (point de référence = centroïde du premier plan) :
  suffisant pour la démonstration, pas un moteur d'empreinte de production.
- **Mono-hôpital** : aucune garantie inter-établissements n'est implémentée.

---

## 12. Perspectives

- **Multi-hôpital** : une **clé BioHash par hôpital**, comparaison via un
  **service biométrique de confiance** (l'hôpital requérant n'obtient jamais les
  gabarits d'un autre), gestion fédérée des consentements.
- **Multi-ville / national** : gouvernance CNDP renforcée, interopérabilité,
  registres de consentement.
- **1:1 (vérification)** : quand une identité présumée existe (bracelet, proche),
  confirmer au lieu de chercher.
- **Anti-spoofing** (détection du vivant), moteurs d'empreinte de production,
  rotation de clé outillée.

---

## 13. Conclusion

Le portage livre un parcours d'urgence **complet et prudent** : la biométrie
**aide** sans jamais décider ; les représentations sont **révocables,
chiffrées, non ré-identifiables hors de l'hôpital** ; les pouvoirs sont
**séparés** ; la conformité marocaine est cadrée et **à valider**. Les mesures de
performance restent **honnêtement « à mesurer »** faute de données/‌modèles dans
l'environnement, mais le harnais, le protocole et les propriétés de sécurité du
BioHash sont **en place et testés**.

---

## 14. Glossaire

- **1:N (identification)** : comparer une capture à N références pour retrouver
  une identité.
- **1:1 (vérification)** : confirmer une identité présumée.
- **BioHash** : code binaire issu d'une projection aléatoire (clé secrète) + 
  binarisation ; révocable, non comparable d'une clé à l'autre.
- **Gabarit (template)** : représentation biométrique ; ici **jamais stockée en
  clair**.
- **FaceNet** : réseau produisant un embedding de visage.
- **FingerCode** : vecteur d'empreinte issu d'un banc de filtres de Gabor.
- **FAR/FRR/EER** : taux de fausse acceptation / faux rejet / taux d'égale
  erreur.
- **Rang-1** : fraction de requêtes dont le bon candidat est en tête.
- **MFA / TOTP** : authentification à plusieurs facteurs / code à usage unique.
- **RBAC** : contrôle d'accès par rôles, **deny-by-default**.
- **HKDF / AES-256-GCM** : dérivation de clé / chiffrement authentifié.
- **CNDP / loi 09-08** : autorité et loi marocaines de protection des données.
- **AIPD** : analyse d'impact relative à la protection des données.

---

## 15. Sources

- **LFW** — **Labeled Faces in the Wild**, University of Massachusetts, Amherst.
- **FVC2002** — **Fingerprint Verification Competition 2002**, Biometric System
  Lab, Université de Bologne.
- **Yale Face Database** (test rapide uniquement).
- **FaceNet** — Schroff et al., *FaceNet: A Unified Embedding for Face
  Recognition and Clustering*, 2015 ; implémentation `facenet-pytorch`.
- **FingerCode** — Jain et al., **Filterbank-Based Fingerprint Matching**, 2000.
- **BioHash / biométrie révocable** — littérature **cancelable biometrics** (random
  projection, BioHashing).
- **Loi n° 09-08** relative à la protection des personnes physiques à l'égard du
  traitement des données à caractère personnel (Maroc) ; délibérations **CNDP**.
- Documentation interne du projet : `docs/SECURITE_E2.md`,
  `docs/CONTRATS_SECURITE.md`, `docs/CHANGELOG_USECASE.md`.

> Les références académiques sont citées pour situer les méthodes ; vérifier les
> éditions/accès exacts avec l'encadrant.
