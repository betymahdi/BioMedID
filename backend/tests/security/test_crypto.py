"""S2 — Chiffrement des gabarits AES-256-GCM (SEC-04, 6.4)."""
from __future__ import annotations

import base64
import os

import pytest

from backend.app.security.config import SecuritySettings
from backend.app.security.crypto import TemplateCrypto
from backend.app.security.errors import DecryptionError, InputValidationError

META = {
    "patient_id": "PAT_001",
    "modality": "face",
    "template_format": "float32-l2-512-v1",
    "engine_version": "2.6.0",
}


def _crypto() -> TemplateCrypto:
    return TemplateCrypto(SecuritySettings.for_testing())


def _template_2048() -> bytes:
    # Un gabarit facial fait 512 float32 = 2048 octets.
    return os.urandom(2048)


def test_round_trip_gabarit_2048_octets():
    crypto = _crypto()
    tpl = _template_2048()
    rec = crypto.encrypt_template(tpl, **META)
    assert set(rec) == {"encrypted_blob", "crypto_nonce", "key_version"}
    out = crypto.decrypt_template(**rec, **META)
    assert out == tpl
    assert len(out) == 2048


def test_le_chiffre_ne_contient_pas_le_gabarit_en_clair():
    crypto = _crypto()
    tpl = _template_2048()
    rec = crypto.encrypt_template(tpl, **META)
    blob = base64.b64decode(rec["encrypted_blob"])
    assert tpl not in blob
    # Aucune fenêtre de 16 octets du gabarit ne se retrouve dans le chiffré.
    assert tpl[:16] not in blob


def test_alteration_du_blob_echoue():
    crypto = _crypto()
    rec = crypto.encrypt_template(_template_2048(), **META)
    tampered = bytearray(base64.b64decode(rec["encrypted_blob"]))
    tampered[0] ^= 0x01
    rec["encrypted_blob"] = base64.b64encode(bytes(tampered)).decode()
    with pytest.raises(DecryptionError):
        crypto.decrypt_template(**rec, **META)


def test_alteration_du_nonce_echoue():
    crypto = _crypto()
    rec = crypto.encrypt_template(_template_2048(), **META)
    tampered = bytearray(base64.b64decode(rec["crypto_nonce"]))
    tampered[0] ^= 0x01
    rec["crypto_nonce"] = base64.b64encode(bytes(tampered)).decode()
    with pytest.raises(DecryptionError):
        crypto.decrypt_template(**rec, **META)


@pytest.mark.parametrize("bad_field", ["patient_id", "modality", "template_format", "engine_version"])
def test_mauvais_aad_echoue(bad_field):
    crypto = _crypto()
    rec = crypto.encrypt_template(_template_2048(), **META)
    bad_meta = dict(META)
    bad_meta[bad_field] = "fingerprint" if bad_field == "modality" else "ALTERE"
    with pytest.raises(DecryptionError):
        crypto.decrypt_template(**rec, **bad_meta)


def test_mauvaise_cle_echoue():
    crypto_a = _crypto()
    crypto_b = _crypto()  # autre trousseau aléatoire
    rec = crypto_a.encrypt_template(_template_2048(), **META)
    with pytest.raises(DecryptionError):
        crypto_b.decrypt_template(**rec, **META)


def test_nonces_uniques_sur_10000_chiffrements():
    crypto = _crypto()
    tpl = _template_2048()
    nonces = {crypto.encrypt_template(tpl, **META)["crypto_nonce"] for _ in range(10000)}
    assert len(nonces) == 10000


def test_rotation_de_key_version():
    settings = SecuritySettings(
        keyring={"v1": os.urandom(32), "v2": os.urandom(32)},
        active_key_version="v2",
        audit_hmac_key=os.urandom(32),
        session_secret=os.urandom(32),
    )
    crypto = TemplateCrypto(settings)
    # Chiffré avec l'ancienne clé v1 : toujours déchiffrable.
    rec_v1 = crypto.encrypt_template(_template_2048(), key_version="v1", **META)
    assert rec_v1["key_version"] == "v1"
    assert crypto.decrypt_template(**rec_v1, **META)
    # Les nouveaux chiffrements utilisent la version active v2.
    rec_default = crypto.encrypt_template(_template_2048(), **META)
    assert rec_default["key_version"] == "v2"


def test_version_de_cle_inconnue_au_dechiffrement():
    crypto = _crypto()
    rec = crypto.encrypt_template(_template_2048(), **META)
    rec["key_version"] = "v999"
    with pytest.raises(DecryptionError):
        crypto.decrypt_template(**rec, **META)


def test_modalite_inconnue_refusee():
    crypto = _crypto()
    with pytest.raises(InputValidationError):
        crypto.encrypt_template(_template_2048(), patient_id="PAT_001", modality="iris",
                                template_format="x", engine_version="2.6.0")


def test_gabarit_vide_refuse():
    crypto = _crypto()
    with pytest.raises(InputValidationError):
        crypto.encrypt_template(b"", **META)


def test_visage_et_empreinte_chiffres_separement():
    crypto = _crypto()
    face = crypto.encrypt_template(_template_2048(), **META)
    finger = crypto.encrypt_template(
        _template_2048(), patient_id="PAT_001", modality="fingerprint",
        template_format="minutiae-v1", engine_version="1.0.0",
    )
    assert face["encrypted_blob"] != finger["encrypted_blob"]
    # On ne peut pas déchiffrer l'empreinte avec les métadonnées du visage.
    with pytest.raises(DecryptionError):
        crypto.decrypt_template(**finger, **META)
