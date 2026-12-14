import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(
    0, str(Path(__file__).parents[1] / "serving/api")
)

from inference_service import run_inference, PredictionError


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.detector = {
            "is_anomaly": True,
            "anomaly_score": 0.9,
            "threshold": 0.5,
        }
        self.classifier = {
            "defect_type": "brown",
            "defect_subtype": None,
            "confidence": 0.95,
            "regions": [],
        }

        self.model = Mock(side_effect=[
            self.detector, self.classifier
        ])
        self.boxes = Mock(return_value=[{"x": 1}])

        self.fake_service = SimpleNamespace(
            run_model=self.model,
            build_boxes=self.boxes,
        )

        self.args = dict(
            data=b"test",
            width=184,
            height=597,
            selected_model="detector",
            classifier="classifier",
            selected_model_name="detector-v2",
            classifier_name="classifier-v1",
            model_choice="champion",
            user_id=1,
            filename="test.png",
            started_at=time.perf_counter(),
            automation_job_id="test-job",
        )

    def execute(self):
        with patch.dict(sys.modules, {
            "model_service": self.fake_service
        }):
            return run_inference(**self.args)

    def test_normal(self):
        self.detector["is_anomaly"] = False
        self.boxes.return_value = []
        record, response = self.execute()

        self.assertEqual(response["prediction"], "normal")
        self.assertIsNone(record["classifier"])
        self.assertFalse(response["review_required"])
        self.model.assert_called_once()

    def test_classified_defect(self):
        record, response = self.execute()

        self.assertEqual(response["prediction"], "defect")
        self.assertEqual(response["defect_type"], "brown")
        self.assertFalse(response["review_required"])
        self.assertEqual(record["id"], "test-job")
        self.assertEqual(record["id"], response["id"])
        self.assertEqual(record["user_id"], 1)
        self.assertEqual(self.model.call_count, 2)

    def test_classifier_failure(self):
        self.model.side_effect = [
            self.detector, RuntimeError("classifier failed")
        ]
        self.boxes.return_value = []

        with self.assertLogs(level="ERROR"):
            record, response = self.execute()

        self.assertEqual(response["prediction"], "defect")
        self.assertTrue(response["review_required"])
        self.assertIsNone(record["classifier"])

    def test_classifier_unavailable(self):
        self.args["classifier"] = None
        self.boxes.return_value = []
        record, response = self.execute()

        self.assertTrue(response["review_required"])
        self.assertIsNone(record["classifier"])
        self.model.assert_called_once()

    def test_missing_boxes(self):
        self.boxes.return_value = []
        _, response = self.execute()
        self.assertTrue(response["review_required"])

    def test_invalid_defect_type(self):
        self.classifier["defect_type"] = "unknown"
        _, response = self.execute()
        self.assertTrue(response["review_required"])

    def test_detector_failure(self):
        self.model.side_effect = RuntimeError("detector failed")

        with self.assertLogs(level="ERROR"):
            with self.assertRaises(PredictionError):
                self.execute()


if __name__ == "__main__":
    unittest.main()
