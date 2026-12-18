"""BioHash — protection révocable des gabarits par projection aléatoire (usecase §4.1).

Principe (cancelable biometrics, type *BioHashing* / random-projection LSH) :

1. À partir d'une **clé secrète de l'hôpital** (hors base, hors code), on dérive
   par HKDF-SHA256 une graine **propre à chaque modalité** (séparation de domaine
   visage / empreinte), puis une **matrice de projection aléatoire** ``R`` de
   taille ``n_bits × input_dim`` (loi normale, déterministe pour une clé donnée).
2. Le gabarit biométrique (embedding visage L2-normalisé, ou FingerCode
   d'empreinte) est **projeté** puis **binarisé** par le signe :
   ``bit_i = 1 si (R·x)_i >= 0 sinon 0``. On obtient un **code binaire** de
   ``n_bits`` bits (empaqueté en octets).
3. La **comparaison se fait dans l'espace BioHash** : similarité de Hamming
   normalisée (fraction de bits identiques), dans ``[0, 1]``.

Propriétés exploitées par le cas d'usage :

- **Révocabilité / cloisonnement** : un BioHash calculé avec une clé **n'est pas
  comparable** à celui d'une autre clé (la similarité tombe au niveau du hasard,
  ≈ 0,5). Compromettre/renouveler la clé invalide tous les BioHash existants.
- **Non-inversibilité pratique** : le signe détruit l'amplitude ; on ne stocke
  jamais le gabarit brut, seulement le code binaire (lui-même chiffré au repos).
- La projection par signe **préserve l'ordre** de la similarité cosinus
  (*sign random projection* : P[bits égaux] = 1 − angle/π), donc la recherche
  1:N reste discriminante.

Aucune dépendance à ``torch`` : ce module n'utilise que ``numpy`` et la
cryptographie standard (HKDF).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# Dimensions d'entrée attendues par modalité.
FACE_INPUT_DIM = 512          # embedding FaceNet L2 (float32-l2-512-v1)
DEFAULT_N_BITS = 256          # longueur du code BioHash

ALLOWED_MODALITIES = frozenset({"face", "fingerprint"})
BIOHASH_VERSION = "biohash-v1"


class BioHashError(Exception):
    """Erreur de construction/comparaison d'un BioHash."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def template_format(modality: str, n_bits: int = DEFAULT_N_BITS) -> str:
    """Format de gabarit BioHash (ex. ``biohash-face-256-v1``)."""
    return f"biohash-{modality}-{n_bits}-v1"


def _derive_seed(key: bytes, modality: str, n_bits: int, input_dim: int) -> int:
    """Graine déterministe propre à (clé, modalité, dimensions) via HKDF-SHA256.

    La modalité et les dimensions entrent dans l'``info`` : changer de clé ou de
    modalité change entièrement la projection (cloisonnement visage/empreinte).
    """
    info = f"biomed-id/biohash/{modality}/{n_bits}x{input_dim}/v1".encode()
    raw = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(key)
    return int.from_bytes(raw, "big")


@dataclass(frozen=True)
class BioHashProjector:
    """Projection aléatoire binarisée, déterministe pour une clé d'hôpital donnée."""

    modality: str
    n_bits: int
    input_dim: int
    _matrix: np.ndarray  # (n_bits, input_dim), float64

    @classmethod
    def from_key(
        cls, key: bytes, *, modality: str, input_dim: int, n_bits: int = DEFAULT_N_BITS
    ) -> BioHashProjector:
        if modality not in ALLOWED_MODALITIES:
            raise BioHashError("INVALID_MODALITY", "Modalité BioHash inconnue")
        if not isinstance(key, (bytes, bytearray)) or len(key) < 16:
            raise BioHashError("INVALID_KEY", "Clé BioHash absente ou trop courte")
        if input_dim <= 0 or n_bits <= 0 or n_bits % 8 != 0:
            raise BioHashError("INVALID_PARAMS", "Dimensions BioHash invalides (n_bits multiple de 8)")
        seed = _derive_seed(bytes(key), modality, n_bits, input_dim)
        rng = np.random.default_rng(seed)
        matrix = rng.standard_normal((n_bits, input_dim))
        return cls(modality=modality, n_bits=n_bits, input_dim=input_dim, _matrix=matrix)

    def project(self, vector: np.ndarray) -> bytes:
        """Projette un gabarit (vecteur de ``input_dim`` réels) en code binaire empaqueté."""
        x = np.asarray(vector, dtype=np.float64).reshape(-1)
        if x.shape[0] != self.input_dim:
            raise BioHashError("INVALID_TEMPLATE", "Dimension du gabarit incompatible avec la projection")
        if not np.isfinite(x).all():
            raise BioHashError("INVALID_TEMPLATE", "Gabarit contenant des valeurs non finies")
        projected = self._matrix @ x
        bits = (projected >= 0.0).astype(np.uint8)
        return np.packbits(bits).tobytes()

    def code_bytes(self) -> int:
        return self.n_bits // 8


def _unpack(code: bytes, n_bits: int) -> np.ndarray:
    arr = np.frombuffer(code, dtype=np.uint8)
    bits = np.unpackbits(arr)
    if bits.shape[0] != n_bits:
        raise BioHashError("INVALID_TEMPLATE", "Longueur du code BioHash incompatible")
    return bits


def hamming_similarity(code_a: bytes, code_b: bytes, *, n_bits: int = DEFAULT_N_BITS) -> float:
    """Similarité de Hamming normalisée (fraction de bits identiques) dans ``[0, 1]``.

    1,0 = codes identiques ; ≈ 0,5 = aucun lien (clés différentes ou identités
    distinctes). On **compare dans l'espace BioHash**, jamais les gabarits bruts.
    """
    a = _unpack(code_a, n_bits)
    b = _unpack(code_b, n_bits)
    equal = int(np.count_nonzero(a == b))
    return equal / n_bits
