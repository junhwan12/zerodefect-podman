import importlib.util
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image

spec = importlib.util.spec_from_file_location(
    "inference_service",
    Path(__file__).parents[1] / "serving/api/inference_service.py",
)
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)

MAX_SIZE = 5 * 1024 * 1024


def make_image(size=(184, 597), fmt="PNG"):
    buffer = BytesIO()
    Image.new("RGB", size).save(buffer, format=fmt)
    return buffer.getvalue()


class ImageValidationTests(unittest.TestCase):
    def assert_error(self, code, func, *args):
        with self.assertRaises(service.ImageInputError) as ctx:
            func(*args)
        self.assertEqual(ctx.exception.status_code, code)

    def test_valid_png(self):
        service.validate_content_type("image/png")
        self.assertEqual(
            service.validate_image(make_image(), MAX_SIZE),
            (184, 597),
        )

    def test_valid_jpeg(self):
        service.validate_content_type("image/jpeg")
        self.assertEqual(
            service.validate_image(make_image(fmt="JPEG"), MAX_SIZE),
            (184, 597),
        )

    def test_invalid_content_type(self):
        self.assert_error(415, service.validate_content_type, "text/plain")

    def test_empty(self):
        self.assert_error(400, service.validate_image, b"", MAX_SIZE)

    def test_oversized(self):
        self.assert_error(413, service.validate_image, b"x" * 11, 10)

    def test_invalid_image(self):
        self.assert_error(400, service.validate_image, b"invalid", MAX_SIZE)

    def test_unsupported_format(self):
        self.assert_error(
            400, service.validate_image, make_image(fmt="GIF"), MAX_SIZE
        )

    def test_wrong_dimensions(self):
        self.assert_error(
            422, service.validate_image, make_image((100, 100)), MAX_SIZE
        )


if __name__ == "__main__":
    unittest.main()
