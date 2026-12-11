
import json

import pytest

from backend.app.fusion.service import ServiceResult
from backend.app.fusion.api_response import (
    build_api_response,
)


def make_result(**overrides):
    values = {
        "case_id": "CASE001",
        "gallery_id": "HOSPITAL001",
        "mode": "face_only",
        "decision": "candidate",
        "candidate_id": "P001",
        "identity_status": "unconfirmed",
        "reason_code": None,
        "score": 0.85,
    }

    values.update(overrides)
    return ServiceResult(**values)


def test_face_only_response():
    response = build_api_response(make_result())

    assert response["mode"] == "degraded"
    assert response["internal_mode"] == "face_only"
    assert response["used_modalities"] == ["face"]
    assert response["candidate_id"] == "P001"
    assert response["identity_status"] == "unconfirmed"
    assert response["score_type"] == "face_cosine_similarity"


def test_multimodal_response():
    result = make_result(
        mode="multimodal",
        score=0.91,
    )

    response = build_api_response(result)

    assert response["mode"] == "multimodal"
    assert response["used_modalities"] == [
        "face", "fingerprint"
    ]
    assert response["score_type"] == "fused_normalized"


def test_fingerprint_only_response():
    result = make_result(
        mode="fingerprint_only",
    )

    response = build_api_response(result)

    assert response["mode"] == "degraded"
    assert response["used_modalities"] == ["fingerprint"]
    assert response["score_type"] == "fingerprint_normalized"


def test_inconclusive_response():
    result = make_result(
        decision="inconclusive",
        candidate_id=None,
        reason_code="NO_MATCH",
        score=0.25,
    )

    response = build_api_response(result)

    assert response["decision"] == "inconclusive"
    assert response["candidate_id"] is None
    assert response["reason_code"] == "NO_MATCH"


def test_no_modality():
    result = make_result(
        mode="none",
        decision="inconclusive",
        candidate_id=None,
        reason_code="NO_MODALITY_AVAILABLE",
        score=None,
    )

    response = build_api_response(result)

    assert response["used_modalities"] == []
    assert response["score"] is None
    assert response["score_type"] is None


def test_invalid_confirmed_identity():
    result = make_result(
        identity_status="confirmed",
    )

    with pytest.raises(ValueError):
        build_api_response(result)


def test_invalid_score():
    result = make_result(score=float("nan"))

    with pytest.raises(ValueError):
        build_api_response(result)


def test_invalid_candidate():
    result = make_result(candidate_id=None)

    with pytest.raises(ValueError):
        build_api_response(result)


def test_json_serialization():
    response = build_api_response(make_result())

    encoded = json.dumps(response)
    decoded = json.loads(encoded)

    assert decoded["case_id"] == "CASE001"
    assert decoded["decision"] == "candidate"


def test_new_score_fields_and_authorization():
    result = make_result(face_score=0.85)
    response = build_api_response(result, authorization_id="AUTH001")
    assert response["authorization_id"] == "AUTH001"
    assert response["face_score"] == pytest.approx(0.85)
    assert response["fingerprint_score"] is None
    assert response["fusion_score"] is None


def test_invalid_authorization_id():
    with pytest.raises(ValueError, match="authorization_id"):
        build_api_response(make_result(), authorization_id="")


def test_inconclusive_cannot_contain_candidate_scores():
    result = make_result(
        candidate_id=None,
        decision="inconclusive",
        reason_code="NO_MATCH",
        face_score=0.82,
    )
    with pytest.raises(ValueError, match="Scores de candidat"):
        build_api_response(result)


def test_invalid_score_for_other_modality():
    with pytest.raises(ValueError, match="Scores interdits"):
        build_api_response(make_result(fingerprint_score=90.0))


def test_json_contains_full_contract_keys():
    response = build_api_response(make_result(face_score=0.85))
    for field_name in (
        "authorization_id", "case_id", "candidate_id", "face_score",
        "fingerprint_score", "fusion_score", "decision", "mode",
        "identity_status", "reason_code",
    ):
        assert field_name in response
