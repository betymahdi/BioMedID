"""Vérifie qu'une extraction faciale n'effectue qu'une seule détection MTCNN."""

import io

import numpy as np
import pytest
import torch
from PIL import Image

from backend.app.biometrics.face import FaceEngine, FaceError, deserialize_template


class DetectorStub:
    def __init__(self, boxes, confidence):
        self.boxes = boxes
        self.confidence = confidence
        self.detect_count = 0
        self.extract_count = 0
        self.received_boxes = None

    def detect(self, image):
        self.detect_count += 1
        return self.boxes, self.confidence

    def extract(self, image, boxes, save_path=None):
        self.extract_count += 1
        self.received_boxes = boxes
        assert save_path is None
        return torch.ones((3, 160, 160), dtype=torch.float32)

    def __call__(self, image):
        pytest.fail("Une deuxième détection MTCNN a été déclenchée")


class RecognizerStub:
    def __call__(self, tensor):
        assert tensor.shape == (1, 3, 160, 160)
        return torch.ones((1, 512), dtype=torch.float32)


def make_engine(boxes, confidence):
    engine = object.__new__(FaceEngine)
    engine.device = torch.device("cpu")
    engine.detector = DetectorStub(boxes, confidence)
    engine.recognizer = RecognizerStub()
    return engine


def make_image():
    output = io.BytesIO()
    Image.new("RGB", (160, 160), "white").save(output, format="PNG")
    return output.getvalue()


def test_one_detection_and_same_boxes_used_for_extraction():
    boxes = np.array([[20.0, 20.0, 140.0, 140.0]], dtype=np.float32)
    engine = make_engine(boxes, np.array([0.99]))

    result = engine.extract_template(make_image(), "image/png")

    assert engine.detector.detect_count == 1
    assert engine.detector.extract_count == 1
    assert engine.detector.received_boxes is boxes
    assert result.quality["detection_confidence"] == pytest.approx(0.99)
    assert deserialize_template(result.template_bytes).numel() == 512


@pytest.mark.parametrize(
    ("boxes", "confidence", "expected_code"),
    [
        (None, [None], "NO_FACE"),
        (np.array([[0, 0, 80, 80], [80, 80, 160, 160]]), [0.99, 0.99], "MULTIPLE_FACES"),
        (np.array([[20, 20, 140, 140]]), [0.50], "LOW_FACE_QUALITY"),
    ],
)
def test_invalid_detections_are_not_extracted(boxes, confidence, expected_code):
    engine = make_engine(boxes, confidence)

    with pytest.raises(FaceError) as error:
        engine.extract_template(make_image(), "image/png")

    assert error.value.code == expected_code
    assert engine.detector.detect_count == 1
    assert engine.detector.extract_count == 0
