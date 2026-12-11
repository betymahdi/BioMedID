import pytest

from backend.app.fusion.contracts import ModalityScores, validate_pair
from backend.app.fusion.calibration import CalibrationProfile, normalize_scores


def make_batch(modality, scores, case_id="CASE-001", gallery_id="HOSPITAL-001", higher=True):
    return ModalityScores(
        case_id=case_id,
        gallery_id=gallery_id,
        modality=modality,
        engine_name="demo-engine",
        engine_version="1.0",
        score_type="raw_score",
        higher_is_better=higher,
        scores=scores,
    )


def make_profile(modality, low=0.0, high=100.0, higher=True):
    return CalibrationProfile(
        modality=modality,
        engine_name="demo-engine",
        engine_version="1.0",
        score_type="raw_score",
        higher_is_better=higher,
        raw_low=low,
        raw_high=high,
        profile_id="DEMO-ONLY",
    )


def test_valid_pair():
    validate_pair(make_batch("face", {"P001": 0.9}), make_batch("fingerprint", {"P001": 88.0}))


def test_case_mismatch():
    with pytest.raises(ValueError, match="CASE_MISMATCH"):
        validate_pair(make_batch("face", {"P001": 0.9}), make_batch("fingerprint", {"P001": 88}, case_id="CASE-002"))


def test_gallery_mismatch():
    with pytest.raises(ValueError, match="GALLERY_ID_MISMATCH"):
        validate_pair(make_batch("face", {"P001": 0.9}), make_batch("fingerprint", {"P001": 88}, gallery_id="HOSPITAL-002"))


def test_patient_mismatch():
    with pytest.raises(ValueError, match="PATIENT_SET_MISMATCH"):
        validate_pair(make_batch("face", {"P001": 0.9}), make_batch("fingerprint", {"P002": 88}))


def test_non_finite_rejected():
    with pytest.raises(ValueError):
        make_batch("face", {"P001": float("nan")}).validate()


def test_normalize_high_is_better():
    result = normalize_scores(
        make_batch("fingerprint", {"P001": 80, "P002": 20}),
        make_profile("fingerprint"),
    )
    assert result == {"P001": pytest.approx(0.8), "P002": pytest.approx(0.2)}


def test_normalize_low_is_better():
    result = normalize_scores(
        make_batch("fingerprint", {"P001": 10, "P002": 90}, higher=False),
        make_profile("fingerprint", higher=False),
    )
    assert result == {"P001": pytest.approx(0.9), "P002": pytest.approx(0.1)}


def test_clamp_to_unit_interval():
    result = normalize_scores(
        make_batch("face", {"P001": 200, "P002": -10}),
        make_profile("face"),
    )
    assert result == {"P001": 1.0, "P002": 0.0}


def test_profile_mismatch_rejected():
    with pytest.raises(ValueError, match="CALIBRATION_PROFILE_MISMATCH"):
        normalize_scores(make_batch("face", {"P001": 0.9}), make_profile("fingerprint"))


def test_invalid_profile_bounds():
    with pytest.raises(ValueError):
        normalize_scores(make_batch("face", {"P001": 0.9}), make_profile("face", low=1, high=1))
