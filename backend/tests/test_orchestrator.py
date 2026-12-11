
from dataclasses import dataclass

from backend.app.fusion.orchestrator import orchestrate


@dataclass
class ExampleFaceScore:
    patient_id: str
    raw_score: float


def face_examples():
    return [
        ExampleFaceScore("P001", 0.90),
        ExampleFaceScore("P002", 0.20),
    ]


def make_decision(
    face_scores,
    fingerprint_scores,
    face_calibrated_scores=None,
):
    return orchestrate(
        face_scores=face_scores,
        fingerprint_scores=fingerprint_scores,
        face_threshold=0.6102,
        fingerprint_threshold=0.70,
        face_calibrated_scores=face_calibrated_scores,
    )


def test_face_only():
    result = make_decision(
        face_scores=face_examples(),
        fingerprint_scores=None,
    )

    assert result.mode == "face_only"
    assert result.decision == "candidate"
    assert result.candidate_id == "P001"
    assert result.identity_status == "unconfirmed"


def test_fingerprint_only():
    result = make_decision(
        face_scores=None,
        fingerprint_scores={
            "P001": 0.95,
            "P002": 0.20,
        },
    )

    assert result.mode == "fingerprint_only"
    assert result.decision == "candidate"
    assert result.candidate_id == "P001"


def test_both_modalities():
    result = make_decision(
        face_scores=face_examples(),
        fingerprint_scores={
            "P001": 0.95,
            "P002": 0.20,
        },
        face_calibrated_scores={
            "P001": 0.90,
            "P002": 0.20,
        },
    )

    assert result.mode == "multimodal"
    assert result.decision == "candidate"
    assert result.candidate_id == "P001"


def test_no_modalities():
    result = make_decision(
        face_scores=None,
        fingerprint_scores=None,
    )

    assert result.mode == "none"
    assert result.decision == "inconclusive"
    assert result.reason_code == "NO_MODALITY_AVAILABLE"


def test_modalities_disagree():
    result = make_decision(
        face_scores=face_examples(),
        fingerprint_scores={
            "P001": 0.10,
            "P002": 0.95,
        },
        face_calibrated_scores={
            "P001": 0.90,
            "P002": 0.20,
        },
    )

    assert result.mode == "multimodal"
    assert result.decision == "inconclusive"
    assert result.reason_code == "MODALITY_DISAGREEMENT"


def test_missing_calibration():
    result = make_decision(
        face_scores=face_examples(),
        fingerprint_scores={
            "P001": 0.95,
            "P002": 0.20,
        },
    )

    assert result.mode == "multimodal"
    assert result.decision == "inconclusive"
    assert result.reason_code == "CALIBRATION_UNAVAILABLE"


def test_empty_face_results():
    result = make_decision(
        face_scores=[],
        fingerprint_scores={
            "P001": 0.95,
        },
    )

    assert result.mode == "multimodal"
    assert result.decision == "inconclusive"
    assert result.reason_code == "NO_MATCH"


def test_unknown_face_only():
    result = make_decision(
        face_scores=[
            ExampleFaceScore("P001", 0.30),
            ExampleFaceScore("P002", 0.20),
        ],
        fingerprint_scores=None,
    )

    assert result.mode == "face_only"
    assert result.decision == "inconclusive"
    assert result.reason_code == "NO_MATCH"


def test_unknown_fingerprint_only():
    result = make_decision(
        face_scores=None,
        fingerprint_scores={
            "P001": 0.35,
            "P002": 0.25,
        },
    )

    assert result.mode == "fingerprint_only"
    assert result.decision == "inconclusive"
    assert result.reason_code == "NO_MATCH"
