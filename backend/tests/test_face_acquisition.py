
import io

import pytest
from PIL import Image

from backend.app.biometrics.face import (
    FaceEngine,
    FaceError,
    MAX_IMAGE_BYTES,
)


# Permet de tester les validations d'entrée sans
# charger FaceNet pour chaque test.
@pytest.fixture
def validation_engine():
    return object.__new__(FaceEngine)


# Le véritable moteur est chargé une seule fois
# pour les tests nécessitant la détection faciale.
@pytest.fixture(scope="module")
def face_engine():
    return FaceEngine(device="cpu")


def create_image_bytes(width, height, image_format="PNG"):
    image = Image.new(
        "RGB",
        (width, height),
        "white",
    )

    buffer = io.BytesIO()
    image.save(buffer, format=image_format)

    return buffer.getvalue()


def test_empty_image(validation_engine):
    with pytest.raises(FaceError) as error:
        validation_engine.extract_template(
            b"",
            "image/png",
        )

    assert error.value.code == "INVALID_IMAGE"


def test_corrupted_image(validation_engine):
    with pytest.raises(FaceError) as error:
        validation_engine.extract_template(
            b"this-is-not-a-real-image",
            "image/png",
        )

    assert error.value.code == "INVALID_IMAGE"


def test_unsupported_mime(validation_engine):
    with pytest.raises(FaceError) as error:
        validation_engine.extract_template(
            b"invalid-content",
            "application/pdf",
        )

    assert error.value.code == "INVALID_IMAGE"


def test_mime_mismatch(validation_engine):
    image_bytes = create_image_bytes(
        160, 160, "JPEG"
    )

    with pytest.raises(FaceError) as error:
        validation_engine.extract_template(
            image_bytes,
            "image/png",
        )

    assert error.value.code == "INVALID_IMAGE"


def test_small_image(validation_engine):
    image_bytes = create_image_bytes(40, 40)

    with pytest.raises(FaceError) as error:
        validation_engine.extract_template(
            image_bytes,
            "image/png",
        )

    assert error.value.code == "INVALID_IMAGE"


def test_oversized_image(validation_engine):
    image_bytes = b"x" * (MAX_IMAGE_BYTES + 1)

    with pytest.raises(FaceError) as error:
        validation_engine.extract_template(
            image_bytes,
            "image/png",
        )

    assert error.value.code == "INVALID_IMAGE"


def test_image_without_face(face_engine):
    image_bytes = create_image_bytes(160, 160)

    with pytest.raises(FaceError) as error:
        face_engine.extract_template(
            image_bytes,
            "image/png",
        )

    assert error.value.code == "NO_FACE"
