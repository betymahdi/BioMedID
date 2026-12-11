
import pytest

from backend.app.fusion.contracts import ModalityScores
from backend.app.fusion.calibration import CalibrationProfile
from backend.app.fusion.service import (
    run_biometric_service,
    ValidatedDecisionSettings,
)


def make_batch(modality, scores):
    if modality == "face":
        return ModalityScores(
            case_id="CASE001",
            gallery_id="HOSPITAL001",
            modality="face",
            engine_name="facenet-pytorch",
            engine_version="2.6.0",
            score_type="cosine_similarity",
            higher_is_better=True,
            scores=scores,
        )

    return ModalityScores(
        case_id="CASE001",
        gallery_id="HOSPITAL001",
        modality="fingerprint",
        engine_name="mock-fingerprint",
        engine_version="test-1",
        score_type="mock_score",
        higher_is_better=True,
        scores=scores,
    )


def make_profile(modality):
    if modality == "face":
        return CalibrationProfile(
            modality="face",
            engine_name="facenet-pytorch",
            engine_version="2.6.0",
            score_type="cosine_similarity",
            higher_is_better=True,
            raw_low=-1.0,
            raw_high=1.0,
            profile_id="face-test-only",
        )

    return CalibrationProfile(
        modality="fingerprint",
        engine_name="mock-fingerprint",
        engine_version="test-1",
        score_type="mock_score",
        higher_is_better=True,
        raw_low=0.0,
        raw_high=100.0,
        profile_id="fingerprint-test-only",
    )


def run_service(**kwargs):
    # Existing synthetic tests opt in to provisional thresholds explicitly.
    experimental = kwargs.pop("allow_experimental_parameters", True)
    return run_biometric_service(
        case_id="CASE001",
        gallery_id="HOSPITAL001",
        allow_experimental_parameters=experimental,
        **kwargs,
    )


def test_face_only():
    result = run_service(
        face_batch=make_batch(
            "face", {"P001": 0.90, "P002": 0.20}
        ),
    )

    assert result.mode == "face_only"
    assert result.decision == "candidate"
    assert result.candidate_id == "P001"
    assert result.identity_status == "unconfirmed"


def test_fingerprint_only():
    result = run_service(
        fingerprint_batch=make_batch(
            "fingerprint", {"P001": 90, "P002": 15}
        ),
        fingerprint_profile=make_profile("fingerprint"),
    )

    assert result.mode == "fingerprint_only"
    assert result.candidate_id == "P001"
    assert result.identity_status == "unconfirmed"


def test_multimodal_agreement():
    result = run_service(
        face_batch=make_batch(
            "face", {"P001": 0.90, "P002": 0.20}
        ),
        fingerprint_batch=make_batch(
            "fingerprint", {"P001": 90, "P002": 15}
        ),
        face_profile=make_profile("face"),
        fingerprint_profile=make_profile("fingerprint"),
    )

    assert result.mode == "multimodal"
    assert result.decision == "candidate"
    assert result.candidate_id == "P001"
    assert result.identity_status == "unconfirmed"


def test_multimodal_disagreement():
    result = run_service(
        face_batch=make_batch(
            "face", {"P001": 0.90, "P002": 0.20}
        ),
        fingerprint_batch=make_batch(
            "fingerprint", {"P001": 15, "P002": 90}
        ),
        face_profile=make_profile("face"),
        fingerprint_profile=make_profile("fingerprint"),
    )

    assert result.mode == "multimodal"
    assert result.decision == "inconclusive"
    assert result.reason_code == "MODALITY_DISAGREEMENT"
    assert result.candidate_id is None


def test_gallery_mismatch():
    face_batch = make_batch(
        "face", {"P001": 0.90}
    )
    fingerprint_batch = make_batch(
        "fingerprint", {"P002": 90}
    )

    with pytest.raises(ValueError, match="PATIENT_SET_MISMATCH"):
        run_service(
            face_batch=face_batch,
            fingerprint_batch=fingerprint_batch,
            face_profile=make_profile("face"),
            fingerprint_profile=make_profile("fingerprint"),
        )


def test_missing_fingerprint_profile():
    with pytest.raises(ValueError, match="CALIBRATION_UNAVAILABLE"):
        run_service(
            fingerprint_batch=make_batch(
                "fingerprint", {"P001": 90}
            ),
        )


def test_no_modality():
    result = run_service()

    assert result.mode == "none"
    assert result.decision == "inconclusive"
    assert result.reason_code == "NO_MODALITY_AVAILABLE"


def test_case_mismatch():
    face_batch = ModalityScores(
        case_id="OTHER_CASE",
        gallery_id="HOSPITAL001",
        modality="face",
        engine_name="facenet-pytorch",
        engine_version="2.6.0",
        score_type="cosine_similarity",
        higher_is_better=True,
        scores={"P001": 0.90},
    )

    with pytest.raises(ValueError, match="CASE_MISMATCH"):
        run_service(face_batch=face_batch)


def test_separate_scores_face_only():
    result = run_service(face_batch=make_batch("face", {"P001": 0.90, "P002": 0.20}))
    assert result.face_score == pytest.approx(0.90)
    assert result.fingerprint_score is None
    assert result.fusion_score is None


def test_separate_scores_fingerprint_only():
    result = run_service(
        fingerprint_batch=make_batch("fingerprint", {"P001": 90, "P002": 15}),
        fingerprint_profile=make_profile("fingerprint"),
    )
    assert result.face_score is None
    assert result.fingerprint_score == pytest.approx(90.0)
    assert result.fusion_score is None
    assert result.score == pytest.approx(0.90)


def test_separate_scores_multimodal():
    result = run_service(
        face_batch=make_batch("face", {"P001": 0.90, "P002": 0.20}),
        fingerprint_batch=make_batch("fingerprint", {"P001": 90, "P002": 15}),
        face_profile=make_profile("face"),
        fingerprint_profile=make_profile("fingerprint"),
    )
    assert result.face_score == pytest.approx(0.90)
    assert result.fingerprint_score == pytest.approx(90.0)
    assert result.fusion_score == pytest.approx(result.score)


def test_inconclusive_has_no_candidate_scores():
    result = run_service(
        face_batch=make_batch("face", {"P001": 0.12, "P002": 0.11}),
    )
    assert result.decision == "inconclusive"
    assert result.face_score is None
    assert result.fingerprint_score is None
    assert result.fusion_score is None


def test_fingerprint_rejected_without_validated_settings():
    with pytest.raises(ValueError, match="UNVALIDATED_DECISION_PARAMETERS"):
        run_service(
            fingerprint_batch=make_batch("fingerprint", {"P001": 90}),
            fingerprint_profile=make_profile("fingerprint"),
            allow_experimental_parameters=False,
        )


def test_multimodal_rejected_without_validated_settings():
    with pytest.raises(ValueError, match="UNVALIDATED_DECISION_PARAMETERS"):
        run_service(
            face_batch=make_batch("face", {"P001": 0.90}),
            fingerprint_batch=make_batch("fingerprint", {"P001": 90}),
            face_profile=make_profile("face"),
            fingerprint_profile=make_profile("fingerprint"),
            allow_experimental_parameters=False,
        )


def test_validated_settings_support_fingerprint_only():
    settings = ValidatedDecisionSettings(
        validation_reference="evaluation/results/fingerprint_validation.csv",
        fingerprint_profile_id="fingerprint-test-only",
        fingerprint_threshold=0.7,
        fingerprint_margin=0.05,
    )
    result = run_service(
        fingerprint_batch=make_batch("fingerprint", {"P001": 90, "P002": 15}),
        fingerprint_profile=make_profile("fingerprint"),
        validated_settings=settings,
        allow_experimental_parameters=False,
    )
    assert result.decision == "candidate"
    assert result.candidate_id == "P001"


def test_validated_settings_support_multimodal():
    settings = ValidatedDecisionSettings(
        validation_reference="evaluation/results/paired_validation.csv",
        fingerprint_profile_id="fingerprint-test-only",
        fingerprint_threshold=0.7,
        fingerprint_margin=0.05,
        face_profile_id="face-test-only",
        fusion_threshold=0.7,
        fusion_margin=0.05,
        face_weight=0.5,
    )
    result = run_service(
        face_batch=make_batch("face", {"P001": 0.90, "P002": 0.20}),
        fingerprint_batch=make_batch("fingerprint", {"P001": 90, "P002": 15}),
        face_profile=make_profile("face"),
        fingerprint_profile=make_profile("fingerprint"),
        validated_settings=settings,
        allow_experimental_parameters=False,
    )
    assert result.mode == "multimodal"
    assert result.decision == "candidate"


def test_validated_settings_reject_wrong_profile():
    settings = ValidatedDecisionSettings(
        validation_reference="evaluation/results/fingerprint_validation.csv",
        fingerprint_profile_id="other-profile",
        fingerprint_threshold=0.7,
        fingerprint_margin=0.05,
    )
    with pytest.raises(ValueError, match="FINGERPRINT_PROFILE_ID_MISMATCH"):
        run_service(
            fingerprint_batch=make_batch("fingerprint", {"P001": 90}),
            fingerprint_profile=make_profile("fingerprint"),
            validated_settings=settings,
            allow_experimental_parameters=False,
        )


def test_face_only_works_without_fingerprint_settings():
    result = run_service(
        face_batch=make_batch("face", {"P001": 0.90, "P002": 0.20}),
        allow_experimental_parameters=False,
    )
    assert result.mode == "face_only"
    assert result.candidate_id == "P001"


def test_invalid_validation_settings_rejected():
    settings = ValidatedDecisionSettings(
        validation_reference="",
        fingerprint_profile_id="fingerprint-test-only",
        fingerprint_threshold=0.7,
        fingerprint_margin=0.05,
    )
    with pytest.raises(ValueError, match="VALIDATION_REFERENCE_REQUIRED"):
        run_service(
            fingerprint_batch=make_batch("fingerprint", {"P001": 90}),
            fingerprint_profile=make_profile("fingerprint"),
            validated_settings=settings,
            allow_experimental_parameters=False,
        )
