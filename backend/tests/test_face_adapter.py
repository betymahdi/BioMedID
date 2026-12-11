
import pytest

from backend.app.biometrics.face import (
    FaceScore,
    ENGINE_VERSION,
)

from backend.app.biometrics.face_adapter import (
    build_face_scores_contract,
)


def make_score(subject_id, value):
    return FaceScore(
        patient_id=subject_id,
        raw_score=value,
        higher_is_better=True,
        engine_version=ENGINE_VERSION,
    )


def test_valid_contract():
    ranking = [
        make_score("P001", 0.89),
        make_score("P002", 0.20),
    ]

    result = build_face_scores_contract(
        case_id="CASE001",
        gallery_id="HOSPITAL001",
        ranking=ranking,
    )

    assert result.case_id == "CASE001"
    assert result.modality == "face"
    assert result.scores["P001"] == 0.89
    assert result.higher_is_better is True


def test_duplicate_patient():
    ranking = [
        make_score("P001", 0.90),
        make_score("P001", 0.80),
    ]

    with pytest.raises(ValueError):
        build_face_scores_contract(
            "CASE001", "HOSPITAL001", ranking
        )


def test_invalid_score():
    ranking = [
        make_score("P001", float("nan")),
    ]

    with pytest.raises(ValueError):
        build_face_scores_contract(
            "CASE001", "HOSPITAL001", ranking
        )


def test_missing_case_id():
    ranking = [
        make_score("P001", 0.90),
    ]

    with pytest.raises(ValueError):
        build_face_scores_contract(
            "", "HOSPITAL001", ranking
        )


def test_empty_ranking():
    result = build_face_scores_contract(
        "CASE001", "HOSPITAL001", []
    )

    assert result.scores == {}
