
import pytest

from backend.app.fusion.decision import fuse_scores


def test_correct_candidate():
    face = {"P001": 0.90, "P002": 0.20}
    finger = {"P001": 0.94, "P002": 0.15}

    result = fuse_scores(face, finger)

    assert result.decision == "candidate"
    assert result.candidate_id == "P001"
    assert result.identity_status == "unconfirmed"
    assert result.fused_score == pytest.approx(0.92)


def test_unknown_patient():
    face = {"P001": 0.30, "P002": 0.20}
    finger = {"P001": 0.35, "P002": 0.25}

    result = fuse_scores(face, finger)

    assert result.decision == "inconclusive"
    assert result.reason_code == "NO_MATCH"


def test_ambiguous_candidates():
    face = {"P001": 0.85, "P002": 0.83}
    finger = {"P001": 0.90, "P002": 0.88}

    result = fuse_scores(face, finger)

    assert result.decision == "inconclusive"
    assert result.reason_code == "AMBIGUOUS_MATCH"


def test_modalities_disagree():
    face = {"P001": 0.90, "P002": 0.20}
    finger = {"P001": 0.15, "P002": 0.95}

    result = fuse_scores(face, finger)

    assert result.decision == "inconclusive"
    assert result.reason_code == "MODALITY_DISAGREEMENT"


def test_missing_fingerprint():
    face = {"P001": 0.90}

    result = fuse_scores(face, {})

    assert result.decision == "inconclusive"
    assert result.reason_code == "MISSING_MODALITY"


def test_different_galleries():
    face = {"P001": 0.90}
    finger = {"P002": 0.95}

    result = fuse_scores(face, finger)

    assert result.decision == "inconclusive"
    assert result.reason_code == "GALLERY_MISMATCH"


def test_invalid_score():
    face = {"P001": 1.50}
    finger = {"P001": 0.90}

    with pytest.raises(ValueError):
        fuse_scores(face, finger)


def test_invalid_weight():
    face = {"P001": 0.90}
    finger = {"P001": 0.95}

    with pytest.raises(ValueError):
        fuse_scores(face, finger, face_weight=1.5)


def test_weighted_fusion():
    face = {"P001": 0.80, "P002": 0.10}
    finger = {"P001": 1.00, "P002": 0.20}

    result = fuse_scores(
        face,
        finger,
        face_weight=0.25
    )

    assert result.decision == "candidate"
    assert result.fused_score == pytest.approx(0.95)


def test_nan_rejected():
    face = {"P001": float("nan")}
    finger = {"P001": 0.90}

    with pytest.raises(ValueError):
        fuse_scores(face, finger)
