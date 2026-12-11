
from dataclasses import dataclass

import pytest

from backend.app.biometrics.face_decision import decide_face


@dataclass
class ExampleScore:
    patient_id: str
    raw_score: float


def make_scores(*items):
    return [
        ExampleScore(
            patient_id=subject_id,
            raw_score=score
        )
        for subject_id, score in items
    ]


def test_candidate():
    scores = make_scores(
        ("P001", 0.89),
        ("P002", 0.20),
    )

    result = decide_face(scores, 0.6102, 0.05)

    assert result.decision == "candidate"
    assert result.candidate_id == "P001"
    assert result.identity_status == "unconfirmed"
    assert result.reason_code is None


def test_no_match():
    scores = make_scores(
        ("P001", 0.40),
        ("P002", 0.30),
    )

    result = decide_face(scores, 0.6102, 0.05)

    assert result.decision == "inconclusive"
    assert result.candidate_id is None
    assert result.reason_code == "NO_MATCH"


def test_ambiguous_match():
    scores = make_scores(
        ("P001", 0.85),
        ("P002", 0.83),
    )

    result = decide_face(scores, 0.6102, 0.05)

    assert result.decision == "inconclusive"
    assert result.candidate_id is None
    assert result.reason_code == "AMBIGUOUS_MATCH"


def test_empty_gallery():
    result = decide_face([], 0.6102, 0.05)

    assert result.decision == "inconclusive"
    assert result.reason_code == "NO_MATCH"


def test_unsorted_scores():
    scores = make_scores(
        ("P001", 0.15),
        ("P002", 0.92),
        ("P003", 0.30),
    )

    result = decide_face(scores, 0.6102, 0.05)

    assert result.candidate_id == "P002"


def test_threshold_boundary():
    scores = make_scores(
        ("P001", 0.6102),
        ("P002", 0.10),
    )

    result = decide_face(scores, 0.6102, 0.05)

    assert result.decision == "candidate"


def test_invalid_threshold():
    with pytest.raises(ValueError):
        decide_face([], 1.5, 0.05)


def test_invalid_margin():
    with pytest.raises(ValueError):
        decide_face([], 0.6102, -0.1)
