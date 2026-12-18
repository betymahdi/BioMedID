"""Préparation des données RÉELLES d'évaluation (§5) — ne fabrique AUCUNE donnée.

Construit un **manifeste d'identités chimériques** : à chaque identité on associe
le **visage d'une personne LFW** et un **doigt FVC2002** de la même étiquette
chimérique (clairement marquée « chimeric » partout). Aucune image n'est copiée
dans Git ; le manifeste ne contient que des chemins/indices et des étiquettes.

Sources et licences (voir ``data/README.md`` et le rapport) :
- **LFW** (Labeled Faces in the Wild) : téléchargeable automatiquement via
  ``sklearn.datasets.fetch_lfw_people`` (usage recherche ; attribution LFW).
- **FVC2002** (Maio, Maltoni, Cappelli, Wayman, Jain, ICPR 2002) : seuls les
  **échantillons « B »** sont publics (10 doigts × 8 images par base). Placer les
  dossiers ``DB1_B/`` … ``DB4_B/`` sous ``data/FVC2002/`` (voir ``data/README.md``).

Plans d'évaluation :
- ``--plan principal`` (défaut) : **DB1_B + DB2_B** uniquement (capteurs optiques,
  ≈ 20 identités chimériques). C'est le plan de référence.
- ``--plan secondaire`` : **DB1_B..DB4_B** (≈ 40 identités) — **capteurs
  hétérogènes, DB4 synthétique (SFinGe)**, résultats purement indicatifs.

On n'impose JAMAIS 100 identités : la galerie suit le nombre de doigts réellement
présents. ``--faces`` et ``--fingers`` plafonnent (mais ne gonflent pas) le nombre
d'identités.

Usage (depuis la racine du dépôt) :
    python scripts/prepare_data.py --seed 42                 # plan principal
    python scripts/prepare_data.py --seed 42 --plan secondaire

Sortie : ``data/chimeric_manifest.json`` (ignoré par Git). Le script **annonce**
précisément ce qui manque (FVC2002, LFW) au lieu d'inventer des données.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_DATA = _ROOT / "data"
_FVC = _DATA / "FVC2002"

# Capteur par base FVC2002 (pour l'annotation des résultats ; cf. data/README.md).
_SENSORS = {
    "DB1_B": "optique (Identix TouchView II)",
    "DB2_B": "optique (Biometrika FX2000)",
    "DB3_B": "capacitif (Precise Biometrics 100 SC)",
    "DB4_B": "synthétique (SFinGe v2.51)",
}
_PLANS = {
    "principal": ["DB1_B", "DB2_B"],
    "secondaire": ["DB1_B", "DB2_B", "DB3_B", "DB4_B"],
}


def _list_fvc_fingers(dbs: list[str]) -> dict[str, list[str]]:
    """Recense les empreintes FVC2002 présentes localement (sans les copier).

    Clé = ``<DB>_<doigt>`` (ex. ``DB1_B_101``) ; valeur = chemins relatifs triés.
    FVC : fichiers nommés ``<finger>_<impression>.tif`` (ex. ``101_1.tif``).
    """
    fingers: dict[str, list[str]] = {}
    if not _FVC.exists():
        return fingers
    for db in dbs:
        db_dir = _FVC / db
        if not db_dir.exists():
            continue
        for img in sorted(db_dir.glob("*.*")):
            if img.suffix.lower() not in {".tif", ".tiff", ".bmp", ".png"}:
                continue
            finger = f"{db}_{img.stem.split('_')[0]}"
            fingers.setdefault(finger, []).append(str(img.relative_to(_ROOT)))
    return fingers


def _load_lfw(min_faces: int):
    try:
        from sklearn.datasets import fetch_lfw_people
    except Exception as exc:  # noqa: BLE001
        print(f"[LFW] scikit-learn indisponible : {exc}", file=sys.stderr)
        return None
    print("[LFW] Téléchargement/chargement LFW via scikit-learn (peut être long la 1re fois)…")
    return fetch_lfw_people(min_faces_per_person=min_faces, resize=1.0)


def build_manifest(
    *,
    seed: int,
    min_faces: int,
    plan: str,
    max_faces: int | None,
    max_fingers: int | None,
    enroll_count: int,
    non_enrolled: int,
) -> dict:
    import numpy as np
    rng = np.random.default_rng(seed)

    dbs = _PLANS[plan]
    # Un doigt n'est exploitable que s'il a au moins (enroll_count + 1) images.
    fingers = {k: v for k, v in _list_fvc_fingers(dbs).items() if len(v) >= enroll_count + 1}
    lfw = _load_lfw(min_faces) if fingers else None

    notes: list[str] = []
    if fingers and lfw is None:
        notes.append("LFW absent : installer scikit-learn et relancer (données visage réelles).")
    if not fingers:
        notes.append(
            f"FVC2002 absent : placer {', '.join(dbs)} sous data/FVC2002/ (voir data/README.md). "
            "Aucune empreinte n'est fabriquée."
        )

    identities: list[dict] = []
    non_enrolled_list: list[dict] = []
    gallery_size = 0
    if lfw is not None and fingers:
        persons = list(range(len(lfw.target_names)))
        finger_ids = sorted(fingers)  # tri déterministe avant mélange
        rng.shuffle(persons)
        rng.shuffle(finger_ids)
        if max_fingers is not None:
            finger_ids = finger_ids[:max_fingers]

        # Personnes LFW ayant assez d'images (>= min_faces, demandé >= 4).
        by_person: dict[int, list[int]] = {}
        for idx, label in enumerate(lfw.target):
            by_person.setdefault(int(label), []).append(idx)
        eligible_persons = [p for p in persons if len(by_person.get(p, [])) >= min_faces]

        n_pairs = min(len(eligible_persons), len(finger_ids))
        if max_faces is not None:
            n_pairs = min(n_pairs, max_faces)

        # On réserve quelques identités « non enrôlées » (cas « non concluant »).
        reserve = max(0, min(non_enrolled, max(0, n_pairs - 1)))
        for k in range(n_pairs):
            p = eligible_persons[k]
            fid = finger_ids[k]
            db = fid.rsplit("_", 1)[0]
            entry = {
                "chimeric_id": f"CHIM_{k:03d}",
                "label": "chimeric",
                "face_person": lfw.target_names[p],
                "face_person_index": int(p),
                "face_image_indices": [int(i) for i in by_person[p]],
                "finger_id": fid,
                "finger_db": db,
                "finger_sensor": _SENSORS.get(db, "inconnu"),
                "finger_images": fingers[fid],
                "enroll_count": enroll_count,
            }
            if k >= n_pairs - reserve:
                entry["enroll_count"] = 0  # jamais enrôlé -> uniquement des requêtes
                entry["role"] = "non_enrolled"
                non_enrolled_list.append(entry)
            else:
                entry["role"] = "enrolled"
                identities.append(entry)
        gallery_size = len(identities)

    manifest = {
        "schema": "biomedid-chimeric-v2",
        "seed": seed,
        "plan": plan,
        "databases": dbs,
        "sensors": {db: _SENSORS.get(db, "inconnu") for db in dbs},
        "min_faces": min_faces,          # réutilisé tel quel par run_usecase_eval (indices LFW cohérents)
        "enroll_count": enroll_count,
        "note": "Identités CHIMÉRIQUES (visage LFW + doigt FVC2002 échantillon B), "
                "étiquetées 'chimeric'. Données réelles ; aucun score ni image fabriqués. "
                "2 captures enrôlées par identité, le reste en requêtes.",
        "gallery_size": gallery_size,
        "non_enrolled_count": len(non_enrolled_list),
        "warning": (
            f"Galerie de {gallery_size} identités chimériques (échantillons FVC2002 « B », "
            f"{len(dbs)} base(s) : {', '.join(dbs)}). Résultats indicatifs, "
            "intervalles d'incertitude larges ; présenter EER et rang-1 avec intervalle."
        ),
        "identities": identities,
        "non_enrolled": non_enrolled_list,
        "missing": notes,
    }
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Préparer les identités chimériques (données réelles).")
    parser.add_argument("--plan", choices=sorted(_PLANS), default="principal",
                        help="principal = DB1_B+DB2_B (optique) ; secondaire = 4 bases (hétérogènes)")
    parser.add_argument("--faces", type=int, default=None,
                        help="plafond d'identités (défaut : tout ce qui est disponible)")
    parser.add_argument("--fingers", type=int, default=None,
                        help="plafond de doigts utilisés (défaut : tous les doigts présents)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--min-faces", type=int, default=4, help="min d'images LFW par personne (>= 4 demandé)")
    parser.add_argument("--enroll", type=int, default=2, help="captures enrôlées par doigt (le reste en requêtes)")
    parser.add_argument("--non-enrolled", type=int, default=6,
                        help="identités réservées non enrôlées (cas « non concluant »), 5 à 10 recommandé")
    args = parser.parse_args()

    manifest = build_manifest(
        seed=args.seed, min_faces=args.min_faces, plan=args.plan,
        max_faces=args.faces, max_fingers=args.fingers,
        enroll_count=args.enroll, non_enrolled=args.non_enrolled,
    )
    _DATA.mkdir(exist_ok=True)
    out = _DATA / "chimeric_manifest.json"
    if not manifest["identities"]:
        print("Aucune paire exploitable. Manifeste existant conservé.", *manifest["missing"], sep="\n")
        return 2
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\nManifeste écrit : {out} (ignoré par Git)")
    print(f"Plan : {manifest['plan']} ({', '.join(manifest['databases'])})")
    print(f"Galerie (enrôlées) : {manifest['gallery_size']} · non enrôlées : {manifest['non_enrolled_count']}")
    print(manifest["warning"])
    if manifest["missing"]:
        print("\nÀ COMPLÉTER (aucune donnée inventée) :")
        for m in manifest["missing"]:
            print(f"  - {m}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
