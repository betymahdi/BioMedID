"""Recherche de galerie 1:N **dans l'espace BioHash** (usecase §4.1).

Adaptation de la recherche de galerie pour comparer des **BioHash** (codes
binaires protégés) et non des embeddings bruts, **sans casser l'extracteur**
d'E3 : ``backend.app.biometrics.face`` reste l'extracteur d'embedding visage
inchangé, et ``face.search_gallery`` (comparaison d'embeddings bruts) conserve
ses tests. La recherche du parcours urgence passe désormais par ce module, qui
ne compare que des codes BioHash de la **même clé d'hôpital**.

Conventions reprises de ``face.search_gallery`` : seules les références
``status == 'active'`` sont comparées ; refus des galeries mal formées, des
identifiants dupliqués, et des formats incompatibles.
"""
from __future__ import annotations

from dataclasses import dataclass

from backend.app.biohash.core import DEFAULT_N_BITS, BioHashError, hamming_similarity


@dataclass(frozen=True)
class BioHashScore:
    patient_id: str
    raw_score: float            # similarité de Hamming normalisée [0, 1]
    higher_is_better: bool = True


def search_gallery_biohash(
    query_code: bytes,
    active_references: list[dict],
    *,
    expected_format: str,
    n_bits: int = DEFAULT_N_BITS,
) -> list[BioHashScore]:
    """Compare un BioHash de requête à une galerie de BioHash (références actives).

    ``active_references`` : liste de dicts ``{patient_id, status, biohash_code,
    template_format}``. Renvoie les scores triés par similarité décroissante.
    """
    if not isinstance(query_code, (bytes, bytearray)):
        raise BioHashError("INVALID_TEMPLATE", "BioHash de requête absent")
    if active_references is None:
        raise BioHashError("INVALID_GALLERY", "Galerie de références absente")

    scores: list[BioHashScore] = []
    seen_ids: set[str] = set()
    for reference in active_references:
        if not isinstance(reference, dict):
            raise BioHashError("INVALID_GALLERY", "Référence de galerie mal formée")
        status = reference.get("status")
        if status not in {"active", "suspended", "revoked"}:
            raise BioHashError("INVALID_GALLERY", "Statut de référence invalide")
        if status != "active":
            continue  # suspendu / révoqué exclus du 1:N (SEC-11, §3.f)

        patient_id = reference.get("patient_id")
        if not isinstance(patient_id, str) or not patient_id.strip():
            raise BioHashError("INVALID_GALLERY", "Identifiant patient invalide")
        if patient_id in seen_ids:
            raise BioHashError("INVALID_GALLERY", "Deux références actives pour le même patient")
        seen_ids.add(patient_id)

        if reference.get("template_format") != expected_format:
            raise BioHashError("TEMPLATE_VERSION_MISMATCH", "Format BioHash de référence incompatible")

        code = reference.get("biohash_code")
        if not isinstance(code, (bytes, bytearray)):
            raise BioHashError("INVALID_TEMPLATE", "Code BioHash de référence manquant")

        similarity = hamming_similarity(bytes(query_code), bytes(code), n_bits=n_bits)
        scores.append(BioHashScore(patient_id=patient_id, raw_score=similarity, higher_is_better=True))

    scores.sort(key=lambda item: item.raw_score, reverse=True)
    return scores
