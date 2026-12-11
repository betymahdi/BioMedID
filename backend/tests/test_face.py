
import numpy as np
import pytest

from backend.app.biometrics.face import (
    FaceError,
    compare_templates,
    deserialize_template,
    search_gallery,
    TEMPLATE_FORMAT,
    ENGINE_VERSION,
)


def make_template(values):
    embedding = np.asarray(values, dtype="<f4")
    embedding = embedding / np.linalg.norm(embedding)
    return embedding.astype("<f4").tobytes()


def test_identical_templates():
    values = np.ones(512, dtype=np.float32)
    template = make_template(values)

    score = compare_templates(template, template)

    assert score == pytest.approx(1.0, abs=1e-5)


def test_different_templates():
    first_values = np.zeros(512, dtype=np.float32)
    second_values = np.zeros(512, dtype=np.float32)

    first_values[0] = 1.0
    second_values[1] = 1.0

    first_template = make_template(first_values)
    second_template = make_template(second_values)

    score = compare_templates(
        first_template,
        second_template
    )

    assert score == pytest.approx(0.0, abs=1e-5)


def test_invalid_template_size():
    with pytest.raises(FaceError) as error:
        deserialize_template(b"invalid")

    assert error.value.code == "TEMPLATE_VERSION_MISMATCH"


def test_nan_template():
    values = np.ones(512, dtype=np.float32)
    values[0] = np.nan

    with pytest.raises(FaceError) as error:
        deserialize_template(values.astype("<f4").tobytes())

    assert error.value.code == "INVALID_TEMPLATE"


def test_revoked_reference_excluded():
    values = np.ones(512, dtype=np.float32)
    template = make_template(values)

    gallery = [
        {
            "patient_id": "P001",
            "template_bytes": template,
            "template_format": TEMPLATE_FORMAT,
            "engine_version": ENGINE_VERSION,
            "status": "revoked"
        }
    ]

    results = search_gallery(template, gallery)

    assert results == []


def test_suspended_reference_excluded():
    values = np.ones(512, dtype=np.float32)
    template = make_template(values)

    gallery = [
        {
            "patient_id": "P001",
            "template_bytes": template,
            "template_format": TEMPLATE_FORMAT,
            "engine_version": ENGINE_VERSION,
            "status": "suspended"
        }
    ]

    results = search_gallery(template, gallery)

    assert results == []


def test_active_reference_included():
    values = np.ones(512, dtype=np.float32)
    template = make_template(values)

    gallery = [
        {
            "patient_id": "P001",
            "template_bytes": template,
            "template_format": TEMPLATE_FORMAT,
            "engine_version": ENGINE_VERSION,
            "status": "active"
        }
    ]

    results = search_gallery(template, gallery)

    assert len(results) == 1
    assert results[0].patient_id == "P001"
    assert results[0].raw_score == pytest.approx(1.0, abs=1e-5)


def test_incompatible_template_format():
    values = np.ones(512, dtype=np.float32)
    template = make_template(values)

    gallery = [
        {
            "patient_id": "P001",
            "template_bytes": template,
            "template_format": "unknown-format",
            "engine_version": ENGINE_VERSION,
            "status": "active"
        }
    ]

    with pytest.raises(FaceError) as error:
        search_gallery(template, gallery)

    assert error.value.code == "TEMPLATE_VERSION_MISMATCH"
