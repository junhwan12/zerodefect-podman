from io import BytesIO
from unittest.mock import patch
from PIL import Image
from fastapi.testclient import TestClient
import main
import model_service
import prediction_service

main.app.dependency_overrides[main.get_current_user] = lambda: (1, "worker")
main.app.state.registry_models = {}
main.app.state.sets = {"champion": {"detector": object(), "classifier": None}}
client = TestClient(main.app)
buffer = BytesIO()
Image.new("RGB", (184, 597)).save(buffer, format="PNG")
files = {"file": ("test.png", buffer.getvalue(), "image/png")}

patch.object(prediction_service, "set_status", return_value="ready").start()
patch.object(main.db, "ENABLED", True).start()
save = patch.object(main.db, "save_inference").start()
model = patch.object(model_service, "run_model").start()

model.return_value = {
    "is_anomaly": False,
    "anomaly_score": 0.1,
    "threshold": 0.5,
}
r = client.post("/predict", files=files)
assert r.status_code == 200, r.text
assert r.json()["prediction"] == "normal"
assert r.json()["review_required"] is False
save.assert_called_once()
model.assert_called_once()
print("Normal prediction: PASS")

model.reset_mock()
r = client.post("/predict", files={
    "file": ("test.txt", b"invalid", "text/plain")
})
assert r.status_code == 415, r.text
model.assert_not_called()
print("Invalid content type: PASS")

model.side_effect = RuntimeError("mock failure")
r = client.post("/predict", files=files)
assert r.status_code == 500, r.text
print("Detector failure handling: PASS")

client.close()
patch.stopall()
print("HTTP integration: 3/3 PASS")
