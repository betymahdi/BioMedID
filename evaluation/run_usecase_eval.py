"""Évaluation du cas d'usage (§5) — exécute le protocole sur données RÉELLES.

Expériences : visage seul / empreinte seule / fusion ; avec et sans BioHash ;
clé **légitime** / **mauvaise clé** / **clé compromise**. Métriques : FAR, FRR,
EER, rang-1, taux de rejet qualité. Sorties : ``docs/results/usecase_metrics.csv``
+ figures, avec **graine** et **taille de galerie**.

Prérequis (sinon la valeur reste « à mesurer », aucune donnée n'est inventée) :
- ``data/chimeric_manifest.json`` (via ``scripts/prepare_data.py``) ;
- images FVC2002 sous ``data/FVC2002/`` ;
- ``torch`` + ``facenet-pytorch`` pour l'extraction visage (FaceNet).

Usage (depuis la racine du dépôt) :
    python evaluation/run_usecase_eval.py --seed 42 --n-bits 256
"""
from __future__ import annotations

import argparse
import csv
import json
import pathlib
import sys

_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

_RESULTS = _ROOT / "docs" / "results"
_MANIFEST = _ROOT / "data" / "chimeric_manifest.json"

CSV_COLUMNS = [
    "experiment", "modality", "biohash", "key_scenario",
    "gallery_size", "seed", "n_bits",
    "EER", "EER_ci_low", "EER_ci_high", "rank1", "rank1_ci_low", "rank1_ci_high",
    "FAR_at_eer", "FRR_at_eer", "quality_reject_rate", "degraded_correct", "degraded_inconclusive",
]


def _bootstrap_eer_ci(genuine, impostor, *, seed: int, n_boot: int = 1000, alpha: float = 0.05):
    """IC bootstrap (percentile) de l'EER — rééchantillonne genuine/impostor avec remise.

    Graine fixée (reproductible). Indispensable à N ≈ 20 : l'EER ponctuel ne doit
    jamais être présenté sans cet intervalle (galerie chimérique minuscule).
    """
    import numpy as np

    from evaluation.usecase.metrics import far_frr_curve
    g = np.asarray(genuine, dtype=float)
    im = np.asarray(impostor, dtype=float)
    if g.size < 2 or im.size < 2:
        return None
    rng = np.random.default_rng(seed)
    eers = []
    for _ in range(n_boot):
        gb = g[rng.integers(0, g.size, g.size)]
        ib = im[rng.integers(0, im.size, im.size)]
        try:
            eers.append(far_frr_curve(gb, ib).eer)
        except ValueError:
            continue
    if len(eers) < 2:
        return None
    lo, hi = np.quantile(eers, [alpha / 2, 1 - alpha / 2])
    return round(float(lo), 4), round(float(hi), 4)


def _bootstrap_rank1_ci(hits, *, seed: int, n_boot: int = 1000, alpha: float = 0.05):
    """IC bootstrap (percentile) du taux de rang-1 — rééchantillonne les succès avec remise."""
    import numpy as np
    arr = np.asarray([1.0 if h else 0.0 for h in hits], dtype=float)
    if arr.size < 2:
        return None
    rng = np.random.default_rng(seed + 777)
    means = [arr[rng.integers(0, arr.size, arr.size)].mean() for _ in range(n_boot)]
    lo, hi = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return round(float(lo), 4), round(float(hi), 4)


def _write_todo_scaffold(reason: str, seed: int, n_bits: int) -> None:
    """Écrit un CSV « à mesurer » (honnête) listant chaque expérience prévue."""
    _RESULTS.mkdir(parents=True, exist_ok=True)
    out = _RESULTS / "usecase_metrics.csv"
    if out.exists():
        print(f"[à mesurer] {reason} CSV existant conservé.")
        return
    rows = []
    for modality in ("face", "fingerprint", "fusion"):
        for biohash in ("off", "on"):
            scenarios = ("legit", "wrong_key", "compromised_key") if biohash == "on" else ("n/a",)
            for scenario in scenarios:
                rows.append({
                    "experiment": f"{modality}_{biohash}_{scenario}", "modality": modality,
                    "biohash": biohash, "key_scenario": scenario, "gallery_size": "à mesurer",
                    "seed": seed, "n_bits": n_bits, "EER": "à mesurer",
                    "EER_ci_low": "à mesurer", "EER_ci_high": "à mesurer", "rank1": "à mesurer",
                    "rank1_ci_low": "à mesurer", "rank1_ci_high": "à mesurer",
                    "FAR_at_eer": "à mesurer", "FRR_at_eer": "à mesurer",
                    "quality_reject_rate": "à mesurer", "degraded_correct": "à mesurer",
                    "degraded_inconclusive": "à mesurer",
                })
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"[à mesurer] {reason}")
    print(f"[à mesurer] Scaffold écrit : {out} (toutes les métriques = « à mesurer »).")


def _extract_features(manifest: dict):
    """Extrait embeddings visage (FaceNet) et FingerCode, répartis enrôlement/requête.

    Renvoie un dict par modalité : {'enroll': {id:[vec]}, 'queries': [(id, vec)],
    'quality': (rejected, total)} ou lève si un prérequis manque.
    """
    import io

    from PIL import Image
    from sklearn.datasets import fetch_lfw_people

    # Visage : nécessite torch + facenet.
    from backend.app.biometrics.face import FaceEngine, FaceError, deserialize_template
    from backend.app.biometrics.fingerprint import (
        FingerprintError,
        deserialize_fingercode,
        extract_fingercode,
    )

    engine = FaceEngine()
    # Réutilise le même min_faces que prepare_data : sinon les face_image_indices
    # du manifeste pointeraient vers un LFW de taille/ordre différents.
    min_faces = int(manifest.get("min_faces", 3))
    lfw = fetch_lfw_people(min_faces_per_person=min_faces, resize=1.0, download_if_missing=False)

    face = {"enroll": {}, "queries": [], "quality": [0, 0]}
    finger = {"enroll": {}, "queries": [], "quality": [0, 0]}

    # Identités enrôlées (galerie) + identités réservées « non enrôlées » (cas
    # « non concluant » : enroll_count == 0 -> uniquement des requêtes, jamais
    # ajoutées à la galerie). On trace clairement les deux rôles.
    for ident in manifest["identities"] + manifest.get("non_enrolled", []):
        cid = ident["chimeric_id"]
        n_enroll = ident.get("enroll_count", 2)
        enrolled = n_enroll > 0

        # --- Visage (LFW) ---
        face_tmpls = []
        for idx in ident["face_image_indices"]:
            img = (lfw.images[idx] * 255).astype("uint8")
            buf = io.BytesIO()
            Image.fromarray(img).convert("RGB").save(buf, format="PNG")
            face["quality"][1] += 1
            try:
                t = engine.extract_template(buf.getvalue(), "image/png")
                face_tmpls.append(deserialize_template(t.template_bytes).numpy().astype("float32"))
            except FaceError:
                face["quality"][0] += 1
        if enrolled and len(face_tmpls) >= n_enroll + 1:
            face["enroll"][cid] = face_tmpls[:n_enroll]
            for q in face_tmpls[n_enroll:]:
                face["queries"].append((cid, q))
        elif not enrolled:
            for q in face_tmpls:
                face["queries"].append((cid, q))  # jamais dans la galerie -> impostor/non concluant

        # --- Empreinte (FVC2002) ---
        finger_tmpls = []
        for path in ident["finger_images"]:
            finger["quality"][1] += 1
            try:
                data = (_ROOT / path).read_bytes()
                mime = {".tif": "image/tiff", ".tiff": "image/tiff", ".png": "image/png",
                        ".bmp": "image/bmp"}[pathlib.Path(path).suffix.lower()]
                t = extract_fingercode(data, mime)
                finger_tmpls.append(deserialize_fingercode(t.template_bytes))
            except FingerprintError:
                finger["quality"][0] += 1
        if enrolled and len(finger_tmpls) >= n_enroll + 1:
            finger["enroll"][cid] = finger_tmpls[:n_enroll]
            for q in finger_tmpls[n_enroll:]:
                finger["queries"].append((cid, q))
        elif not enrolled:
            for q in finger_tmpls:
                finger["queries"].append((cid, q))

    return {"face": face, "fingerprint": finger}


def _run(seed: int, n_bits: int) -> int:
    import numpy as np

    from evaluation.usecase.experiment import (
        fuse_scored,
        genuine_impostor_rank1,
        make_biohash_projector,
        pair_probes,
        score_queries,
    )
    from evaluation.usecase.metrics import (
        far_frr_curve,
        quality_reject_rate,
        rank1_rate,
    )

    if not _MANIFEST.exists():
        _write_todo_scaffold("Manifeste absent (lancer scripts/prepare_data.py).", seed, n_bits)
        return 2
    manifest = json.loads(_MANIFEST.read_text(encoding="utf-8"))
    if not manifest.get("identities"):
        _write_todo_scaffold("Manifeste sans identités (LFW/FVC2002 manquants).", seed, n_bits)
        return 2

    try:
        feats = _extract_features(manifest)
    except Exception as exc:  # noqa: BLE001 - torch/FVC absents, etc.
        _write_todo_scaffold(f"Extraction impossible : {exc}", seed, n_bits)
        return 2

    # Vérifie (sans muter) que la galerie est identique entre modalités : sur des
    # identités chimériques réelles, chaque sujet a visage ET doigt, donc les
    # galeries coïncident et la fusion (intersection) couvre la même galerie.
    g_face = len(feats["face"]["enroll"])
    g_finger = len(feats["fingerprint"]["enroll"])
    if g_face != g_finger:
        print(f"[galerie] AVERTISSEMENT : galeries différentes (visage={g_face}, "
              f"empreinte={g_finger}). La fusion utilise l'intersection des sujets ; "
              "pour des métriques strictement comparables, enrôler les mêmes identités "
              "dans les deux modalités.")
    else:
        print(f"[galerie] taille identique visage/empreinte/fusion : {g_face} identités.")
    print(manifest.get("warning", ""))
    print(f"[évaluation] graine={seed}, n_bits={n_bits}, galerie visage={g_face}, empreinte={g_finger}.")

    rng_key = np.random.default_rng(seed).bytes
    legit = rng_key(32)
    wrong = np.random.default_rng(seed + 1).bytes(32)
    dims = {"face": 512, "fingerprint": 640}
    rows = []
    scored_cache = {}

    def add_row(modality, biohash, scenario, scores, quality):
        genuine, impostor, hits = genuine_impostor_rank1(scores)
        gallery_size = len(scores[0][1]) if scores else 0
        m = far_frr_curve(genuine, impostor) if len(genuine) and len(impostor) else None
        eer_ci = _bootstrap_eer_ci(genuine, impostor, seed=seed) if m else None
        rank1_ci = _bootstrap_rank1_ci(hits, seed=seed) if hits else None
        experiment = f"{modality}_{biohash}_{scenario}"
        correct = inconclusive = "n/a"
        if modality != "fusion" and biohash == "on" and scores:
            from backend.app.biohash.search import BioHashScore
            from backend.app.biometrics.face_decision import decide_face
            from backend.app.emergency.service import (
                AMBIGUITY_MARGIN,
                DEGRADED_THRESHOLD,
            )
            decisions = [
                (subject, decide_face([BioHashScore(pid, score) for pid, score in mapping.items()],
                                      DEGRADED_THRESHOLD, AMBIGUITY_MARGIN).candidate_id)
                for subject, mapping in scores
            ]
            correct = round(sum(subject == chosen for subject, chosen in decisions) / len(decisions), 4)
            inconclusive = round(sum(chosen is None for _, chosen in decisions) / len(decisions), 4)
        rows.append({
            "experiment": experiment, "modality": modality, "biohash": biohash,
            "degraded_correct": correct, "degraded_inconclusive": inconclusive,
            "key_scenario": scenario, "gallery_size": gallery_size, "seed": seed, "n_bits": n_bits,
            "EER": round(m.eer, 4) if m else "à mesurer",
            "EER_ci_low": eer_ci[0] if eer_ci else "à mesurer",
            "EER_ci_high": eer_ci[1] if eer_ci else "à mesurer",
            "rank1": round(rank1_rate(hits), 4) if hits else "à mesurer",
            "rank1_ci_low": rank1_ci[0] if rank1_ci else "à mesurer",
            "rank1_ci_high": rank1_ci[1] if rank1_ci else "à mesurer",
            "FAR_at_eer": round(float(m.far[np.argmin(np.abs(m.far - m.frr))]), 4) if m else "à mesurer",
            "FRR_at_eer": round(float(m.frr[np.argmin(np.abs(m.far - m.frr))]), 4) if m else "à mesurer",
            "quality_reject_rate": round(quality_reject_rate(*quality), 4) if quality[1] else "à mesurer",
        })

    scenarios = (("off", "n/a"), ("on", "legit"), ("on", "wrong_key"), ("on", "compromised_key"))
    for modality in ("face", "fingerprint"):
        data = feats[modality]
        project = make_biohash_projector(legit, modality=modality, input_dim=dims[modality], n_bits=n_bits)
        wrong_project = make_biohash_projector(wrong, modality=modality, input_dim=dims[modality], n_bits=n_bits)
        for mode, scenario in scenarios:
            if mode == "off":
                scores = score_queries(data["enroll"], data["queries"])
            elif scenario == "compromised_key":
                # Connaître la clé ne modifie pas les scores à captures identiques.
                scores = scored_cache[modality, "on", "legit"]
            else:
                scores = score_queries(data["enroll"], data["queries"],
                                       project_query=wrong_project if scenario == "wrong_key" else project,
                                       project_gallery=project, n_bits=n_bits)
            scored_cache[modality, mode, scenario] = scores
            add_row(modality, mode, scenario, scores, data["quality"])

    quality = tuple(a + b for a, b in zip(feats["face"]["quality"], feats["fingerprint"]["quality"], strict=True))
    for mode, scenario in scenarios:
        faces, fingers = pair_probes(scored_cache["face", mode, scenario],
                                    scored_cache["fingerprint", mode, scenario])
        add_row("fusion", mode, scenario, fuse_scored(faces, fingers), quality)

    if not any(row["gallery_size"] for row in rows):
        _write_todo_scaffold("Aucune galerie exploitable après contrôle qualité.", seed, n_bits)
        return 2
    _RESULTS.mkdir(parents=True, exist_ok=True)
    out = _RESULTS / "usecase_metrics.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Métriques écrites : {out} (graine={seed}, n_bits={n_bits}).")
    _maybe_plot(rows)
    return 0


def _maybe_plot(rows: list[dict]) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:  # noqa: BLE001
        return
    measured = [r for r in rows if isinstance(r["EER"], (int, float))]
    if not measured:
        return
    labels = [r["experiment"] for r in measured]
    eers = [r["EER"] for r in measured]
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.bar(labels, eers, color="#38bdf8")
    ax.set_ylabel("EER")
    ax.set_title("EER par expérience (données réelles)")
    plt.xticks(rotation=45, ha="right")
    fig.tight_layout()
    fig.savefig(_RESULTS / "eer_by_experiment.png", dpi=120)
    print(f"Figure écrite : {_RESULTS / 'eer_by_experiment.png'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Évaluation du cas d'usage (données réelles).")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--n-bits", type=int, default=256)
    args = parser.parse_args()
    return _run(args.seed, args.n_bits)


if __name__ == "__main__":
    raise SystemExit(main())
