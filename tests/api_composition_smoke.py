"""API wiring smoke test. No real DB, GPU, or model loading; no lifespan startup."""
import main
import prediction_service
from fastapi.testclient import TestClient
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4
from io import BytesIO
from PIL import Image
from metrics import predict_requests
from routes import training
main.app.state.sets={'champion':{'detector':None,'classifier':None,'failed':False}}
main.app.state.registry_models={}
client=TestClient(main.app)
assert client.get('/health').json()=={'status':'degraded','model_loaded':False,'classifier_loaded':False}
assert client.get('/ready').status_code==503
assert client.get('/auth/me').status_code==401
assert client.get('/auth/grafana-proxy').status_code==401
assert client.get('/training/jobs').status_code==401
main.app.dependency_overrides[main.get_current_user]=lambda:(1,'worker')
assert client.get('/training/jobs').status_code==403
assert client.get('/inference/history/workers').status_code==403
assert client.get('/auth/grafana-proxy').headers['X-DefectCatch-User']=='defectcatch-1'
main.app.dependency_overrides[main.get_current_user]=lambda:(1,'admin')
with patch.object(training,'call_training_gpu',return_value=[]) as gpu:
 assert client.get('/training/jobs').status_code==200
 gpu.assert_called_once_with('GET','/jobs')
assert client.get('/training/jobs/invalid/log').status_code==404
main.app.dependency_overrides[main.get_current_user]=lambda:(1,'worker')
assert client.put('/inference/'+str(uuid4())+'/review',json={'label':'defect'}).status_code==422
main.app.state.sets['champion']['detector']=object()
assert client.get('/ready').status_code==200
assert client.get('/health').json()['model_loaded'] is True
assert client.post('/predict',files={'file':('bad.txt',b'x','text/plain')}).status_code==415
buf=BytesIO();Image.new('RGB',(184,597)).save(buf,format='PNG'); data=buf.getvalue()
with patch.object(prediction_service,'run_inference',return_value=({'id':str(uuid4())},{'review_required':False,'prediction':'normal'})) as infer,patch.object(main.db,'ENABLED',False):
 r=client.post('/predict',files={'file':('ok.png',data,'image/png')});assert r.status_code==200,r.text
 infer.assert_called_once(); assert r.json()['prediction']=='normal'
assert 'defectcatch_predict_requests_total' in client.get('/metrics').text
client.close()
print('API smoke PASS: health/readiness, authentication/authorization, training routing, review validation, prediction and metrics (mocked external dependencies)')
