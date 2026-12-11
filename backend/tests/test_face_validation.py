"""Contrôles de robustesse des scores et des références (sans modèle pré-entraîné)."""
from dataclasses import dataclass

import numpy as np
import pytest

from backend.app.biometrics.face import (
    ENGINE_VERSION,
    TEMPLATE_FORMAT,
    FaceError,
    search_gallery,
)
from backend.app.biometrics.face_decision import decide_face


@dataclass
class ExampleScore:
    patient_id: str
    raw_score: float


def make_template():
    values = np.zeros(512, dtype="<f4")
    values[0] = 1.0
    return values.tobytes()


def make_reference(subject_id="P001", **changes):
    reference = {
        "patient_id": subject_id,
        "status": "active",
        "template_format": TEMPLATE_FORMAT,
        "engine_version": ENGINE_VERSION,
        "template_bytes": make_template(),
    }
    reference.update(changes)
    return reference


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), 1.5, -1.5, True])
def test_invalid_candidate_score(value):
    with pytest.raises(ValueError, match="Score facial invalide"):
        decide_face([ExampleScore("P001", value)], 0.6102, 0.05)


@pytest.mark.parametrize("field,value", [
    ("similarity_threshold", float("nan")),
    ("similarity_threshold", float("inf")),
    ("ambiguity_margin", float("nan")),
    ("ambiguity_margin", float("-inf")),
])
def test_invalid_decision_parameters(field, value):
    arguments = {"similarity_threshold": 0.6102, "ambiguity_margin": 0.05}
    arguments[field] = value
    with pytest.raises(ValueError, match="invalide"):
        decide_face([], **arguments)


def test_duplicate_decision_patient():
    with pytest.raises(ValueError, match="dupliqué"):
        decide_face([ExampleScore("P001", 0.9), ExampleScore("P001", 0.2)], 0.6102, 0.05)


def test_invalid_decision_patient():
    with pytest.raises(ValueError, match="patient invalide"):
        decide_face([ExampleScore("  ", 0.9)], 0.6102, 0.05)


def test_duplicate_active_gallery_patient():
    with pytest.raises(FaceError) as failure:
        search_gallery(make_template(), [make_reference(), make_reference()])
    assert failure.value.code == "INVALID_GALLERY"


def test_inactive_reference_does_not_conflict_with_active_version():
    results = search_gallery(
        make_template(),
        [make_reference(status="revoked"), make_reference()],
    )
    assert len(results) == 1
    assert results[0].patient_id == "P001"


@pytest.mark.parametrize("changes,expected_code", [
    ({"patient_id": ""}, "INVALID_GALLERY"),
    ({"status": "unknown"}, "INVALID_GALLERY"),
    ({"template_format": "wrong"}, "TEMPLATE_VERSION_MISMATCH"),
    ({"engine_version": "old"}, "TEMPLATE_VERSION_MISMATCH"),
    ({"template_bytes": None}, "INVALID_TEMPLATE"),
])
def test_gallery_invalid_metadata(changes, expected_code):
    with pytest.raises(FaceError) as failure:
        search_gallery(make_template(), [make_reference(**changes)])
    assert failure.value.code == expected_code


def test_invalid_query_with_empty_gallery():
    with pytest.raises(FaceError) as failure:
        search_gallery(b"broken", [])
    assert failure.value.code == "TEMPLATE_VERSION_MISMATCH"


def test_empty_valid_gallery():
    assert search_gallery(make_template(), []) == []
