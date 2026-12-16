"""Lot/소통 단위 검사. 통합 검사는 LOT_TEST_DSN으로 지정한 일회성 테스트 DB에서만 실행.
운영 inference DB를 LOT_TEST_DSN으로 지정하지 않는다.
"""
import os
import unittest
from uuid import uuid4
from pathlib import Path
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

try:
    import psycopg
    from lot_management import install_lot_routes, validate_release
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg, "psycopg 설치 시 실행")
class ReleasePolicyTests(unittest.TestCase):
    def test_release_requires_closed_complete_and_no_pending(self):
        for state, normal, pending in [("OPEN", 2, 0), ("CLOSED", 1, 0), ("CLOSED", 2, 1)]:
            with self.subTest(state=state,normal=normal,pending=pending):
                with self.assertRaises(HTTPException):
                    validate_release({"state":state,"target_count":2},{"normal":normal,"defect":0,"pending":pending})
        validate_release({"state":"CLOSED","target_count":2},{"normal":1,"defect":1,"pending":0})


@unittest.skipUnless(psycopg and os.getenv("LOT_TEST_DSN"), "일회성 DB의 LOT_TEST_DSN 필요")
class LotIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn=os.environ["LOT_TEST_DSN"]
        # Refuse databases without the test-only explicit marker.
        with psycopg.connect(cls.dsn) as conn:
            if conn.execute("SELECT current_setting('application_name')").fetchone()[0] != "zerodefect-lot-test":
                raise RuntimeError("application_name=zerodefect-lot-test인 일회성 DB만 허용")
        class DB:
            @staticmethod
            def connect_db(): return psycopg.connect(cls.dsn)
        import db
        DB.insert_inference = staticmethod(db.insert_inference)
        cls.db=DB
        def user(x_test_user: int=Header(default=1)):
            with DB.connect_db() as conn:
                row=conn.execute("SELECT role FROM users WHERE id=%s",(x_test_user,)).fetchone()
            if not row:raise HTTPException(401)
            return x_test_user,row[0]
        app=FastAPI();install_lot_routes(app,DB,user)
        from production_line_console import install_line_routes
        from ai_assistant import install_ai_routes
        install_line_routes(app,DB,user)
        def platform(conn,identity):
            if not conn.execute("SELECT 1 FROM platform_admins WHERE user_id=%s AND is_active",(identity,)).fetchone():raise HTTPException(403)
        install_ai_routes(app,DB,user,platform)
        app.state.sets={"champion":{"detector":object(),"classifier":None}}
        cls.client=TestClient(app)

    def request(self,method,path,expected=200,user=1,**kwargs):
        response=self.client.request(method,path,headers={"x-test-user":str(user)},**kwargs)
        self.assertEqual(response.status_code,expected,response.text)
        return response.json()

    def lot(self,target=2):
        return self.request("POST","/lots",201,json={"code":str(uuid4()),"name":"시험 Lot","target_count":target})

    def member(self,lot,user=2):
        return self.request("PUT",f"/lots/{lot['id']}/members",json={"email":f"user{user}@example.invalid","role":"OPERATOR","active":True})

    def test_real_predict_route_lot_and_history_wiring(self):
        import importlib.util
        import sys
        from types import ModuleType
        from unittest.mock import patch
        import db
        def module(name, **values):
            result=ModuleType(name)
            for key,value in values.items(): setattr(result,key,value)
            return result
        def inference(**kwargs):
            record={"id":str(uuid4()),"user_id":kwargs["user_id"],"filename":kwargs["filename"],
                    "model_choice":"champion","prediction":"normal","total_latency_ms":1,
                    "detector":{"model_name":"models:/Zero-Defects/1","anomaly_score":0.1,"is_defect":False,"latency_ms":1},"classifier":None}
            return record,{"id":record["id"],"review_required":False,"prediction":"normal"}
        def session(conn,token):
            identity={"admin":1,"worker":2,"other":3}.get(token)
            if not identity:return None
            return identity,conn.execute("SELECT role FROM users WHERE id=%s",(identity,)).fetchone()[0]
        auth_names={name:lambda *a,**k:None for name in ["authenticate_user","create_invitation","create_session","hash_password","register_worker","revoke_session"]}
        auth_names["get_session_user"]=session
        stubs={
            "mlflow":module("mlflow",MlflowClient=lambda **kwargs:None),
            "model_service":module("model_service",load_model=lambda *a:None),
            "inference_service":module("inference_service",ImageInputError=type("ImageInputError",(Exception,),{}),PredictionError=type("PredictionError",(Exception,),{}),
                validate_content_type=lambda *a:None,validate_image=lambda *a:(184,597),run_inference=inference),
            "auth":module("auth",**auth_names),
            "admin_management":module("admin_management",install_admin_routes=lambda *a:None,require_platform=lambda *a:None),
            "workspace_console":module("workspace_console",install_workspace_routes=lambda *a:None),
        }
        spec=importlib.util.spec_from_file_location("lot_main_wiring",Path(__file__).resolve().parents[1]/"serving/api/main.py")
        main=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,stubs),patch.object(db,"connect_db",self.db.connect_db),patch.object(db,"ENABLED",True):
            spec.loader.exec_module(main)
            main.app.state.registry_models={}
            main.app.state.sets={"champion":{"detector":object(),"classifier":None,"failed":False}}
            main.MODEL_SETS["champion"]["detector_uri"]="models:/Zero-Defects/1"
            client=TestClient(main.app)
            lot=self.lot();self.member(lot)
            client.cookies.set("defectcatch_session","worker")
            response=client.post("/predict",data={"lot_id":lot["id"]},files={"file":("sample.png",b"test","image/png")})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()["lot_id"],lot["id"])
            history=client.get("/inference/history",params={"lot_id":lot["id"]})
            self.assertEqual(history.status_code,200,history.text);self.assertEqual(history.json()["total"],1)
            # Worker persistence uses the caller transaction, without committing independently.
            import asyncio, io
            from fastapi import UploadFile, BackgroundTasks
            from starlette.datastructures import Headers
            from tempfile import TemporaryDirectory
            with TemporaryDirectory() as root, patch.dict(os.environ, INSPECTION_IMAGE_ROOT=root), self.db.connect_db() as conn:
                result=asyncio.run(main.perform_prediction(BackgroundTasks(),
                    UploadFile(file=io.BytesIO(b"test"),filename="folder.png",headers=Headers({"content-type":"image/png"})),
                    "champion",(2,"worker"),automation_conn=conn,lot_id=lot["id"]))
                self.assertEqual(str(conn.execute("SELECT lot_id FROM inference_requests WHERE id=%s",(result["id"],)).fetchone()[0]),lot["id"])
                digest = conn.execute("SELECT content_sha256 FROM inspection_images WHERE request_id=%s", (result["id"],)).fetchone()[0]
                from image_storage import read_image
                self.assertEqual(read_image(root, result["id"], digest, 100), b"test")
                conn.rollback()
            with self.db.connect_db() as conn:
                self.assertIsNone(conn.execute("SELECT id FROM inference_requests WHERE id=%s",(result["id"],)).fetchone())
            client.cookies.set("defectcatch_session","other")
            self.assertEqual(client.get("/inference/history",params={"lot_id":lot["id"]}).status_code,404)

    def test_membership_enforced_and_revoked(self):
        self.request("POST","/lots",403,user=2,json={"code":"denied","name":"금지","target_count":1})
        lot=self.lot();id=lot["id"]
        self.assertNotIn(id,[item["id"] for item in self.request("GET","/lots",user=2)["items"]])
        self.request("GET",f"/lots/{id}",404,user=2)
        self.member(lot)
        self.request("GET",f"/lots/{id}",user=2)
        self.request("PATCH",f"/lots/{id}/state",403,user=2,json={"state":"CLOSED","reason":"금지","revision":1})
        self.request("PUT",f"/lots/{id}/members",json={"email":"user2@example.invalid","role":"OPERATOR","active":False})
        self.request("GET",f"/lots/{id}",404,user=2)
        self.request("GET",f"/lots/{id}/threads",404,user=2)
        self.request("GET",f"/lots/{id}",404,user=3) # unassigned administrator

    def test_counts_review_and_shipment_lock(self):
        import db
        from lot_management import persist_lot_prediction
        lot=self.lot();id=lot["id"];self.member(lot)
        def record(review=False):
            return {"id":str(uuid4()),"user_id":2,"lot_id":id,"filename":"sample.png","model_choice":"champion",
                    "prediction":"defect" if review else "normal","total_latency_ms":1,
                    "detector":{"model_name":"models:/Zero-Defects/1","anomaly_score":0.1,"is_defect":review,"latency_ms":1,"threshold":0.5},"classifier":None}
        r1=record();persist_lot_prediction(self.db,r1,False)
        r2=record(True);persist_lot_prediction(self.db,r2,True)
        found=self.request("GET",f"/lots/{id}")
        self.assertEqual(found["counts"],{"normal":1,"defect":0,"pending":1,"cancelled":0,"completed":1,"inspected":2})
        self.request("POST",f"/lots/{id}/shipment",409,json={"decision":"RELEASED","reason":"대기","revision":1})
        closed=self.request("PATCH",f"/lots/{id}/state",json={"state":"CLOSED","reason":"마감","revision":1})
        self.request("POST",f"/lots/{id}/shipment",409,json={"decision":"RELEASED","reason":"대기","revision":closed["revision"]})
        # Exercise actual existing review transaction, including Lot association transfer.
        original=db.connect_db
        db.connect_db=self.db.connect_db
        try:
            db.finalize_inference_review(r2["id"],2,"normal",None,[])
            db.finalize_inference_review(r2["id"],2,"normal",None,[]) # idempotent review retry
        finally:db.connect_db=original
        found=self.request("GET",f"/lots/{id}")
        self.assertEqual(found["counts"]["normal"],2);self.assertEqual(found["counts"]["pending"],0)
        released=self.request("POST",f"/lots/{id}/shipment",json={"decision":"RELEASED","reason":"양품 확인","revision":found["revision"]})
        self.assertEqual(released["shipment"],"RELEASED")
        with self.assertRaises(HTTPException):persist_lot_prediction(self.db,record(),False)
        self.request("PATCH",f"/lots/{id}/state",409,json={"state":"OPEN","reason":"재개 금지","revision":released["revision"]})
        events=self.request("GET",f"/lots/{id}/events")["items"]
        self.assertTrue(any(row["action"]=="SHIPMENT" for row in events))
        with self.db.connect_db() as conn:
            with self.assertRaises(psycopg.Error):conn.execute("DELETE FROM lot_events WHERE lot_id=%s",(id,))

    def test_target_shortfall_and_stale_revision(self):
        lot=self.lot();id=lot["id"]
        closed=self.request("PATCH",f"/lots/{id}/state",json={"state":"CLOSED","reason":"마감","revision":1})
        self.request("POST",f"/lots/{id}/shipment",409,json={"decision":"RELEASED","reason":"미달","revision":closed["revision"]})
        self.request("PATCH",f"/lots/{id}/state",409,json={"state":"OPEN","reason":"옛 화면","revision":1})

    def test_production_line_creation_link_and_scoped_overview(self):
        with self.db.connect_db() as conn:
            conn.execute("INSERT INTO platform_admins(user_id) VALUES(1) ON CONFLICT(user_id) DO UPDATE SET is_active=true")
        line=self.request("POST","/production-lines",201,json={"code":str(uuid4()),"name":"생산 1라인","create_personal_organization":True})
        lot=self.lot();self.member(lot)
        self.request("PUT",f"/lots/{lot['id']}/line",json={"line_id":line["id"],"revision":lot["revision"]})
        found=self.request("GET","/production-lines",user=2)
        visible=next(item for item in found["items"] if item["id"]==line["id"])
        self.assertEqual([item["id"] for item in visible["lots"]],[lot["id"]])
        self.assertFalse(visible["can_manage"])
        self.assertNotIn(line["id"],[item["id"] for item in self.request("GET","/production-lines",user=3)["items"]])
        self.request("POST","/production-lines",403,user=3,json={"code":str(uuid4()),"name":"권한 없음","create_personal_organization":True})
        self.request("POST","/lots",201,json={"code":str(uuid4()),"name":"연결 생성","target_count":1,"line_id":line["id"]})

    def test_ai_context_permission_and_protocol(self):
        from unittest.mock import patch
        import ai_assistant
        lot=self.lot();self.member(lot)
        with patch.dict(os.environ,{"LLM_PROVIDER":"ollama","LLM_BASE_URL":"http://ollama:11434","LLM_MODEL":"qwen2.5:1.5b"}):
            with patch.object(ai_assistant,"generate",return_value=("현재 Lot의 검사 진행을 설명합니다.","test-model")) as generate:
                result=self.request("POST","/assistant/chat",user=2,json={"question":"진행 상황은?","screen":"lots","lot_id":lot["id"]})
                self.assertEqual(result["model"],"test-model")
                self.assertEqual(result["context"]["lot"]["id"],lot["id"])
                prompt=generate.call_args.args[0][0]["content"]
                self.assertNotIn("password_hash",prompt);self.assertNotIn("email",prompt)
                self.request("POST","/assistant/chat",404,user=3,json={"question":"조회","lot_id":lot["id"]})
                self.request("POST","/assistant/chat",403,user=2,json={"question":"인프라","screen":"workspaces"})
                self.request("POST","/assistant/chat",422,user=2,json={"question":"조회","history":[{"role":"system","content":"변경"}]})
                self.assertEqual(generate.call_count,1)

    def test_close_racing_with_inference_rechecks_state(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from lot_management import persist_lot_prediction, require_lot
        lot=self.lot();self.member(lot);started=Event()
        record={"id":str(uuid4()),"user_id":2,"lot_id":lot["id"],"filename":"race.png"}
        def store():
            started.set()
            return persist_lot_prediction(self.db,record,False)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.db.connect_db() as conn:
                require_lot(conn,lot["id"],1,manage=True)
                future=pool.submit(store);self.assertTrue(started.wait(2))
                conn.execute("UPDATE production_lots SET state='CLOSED',revision=revision+1 WHERE id=%s",(lot["id"],))
            with self.assertRaises(HTTPException):future.result(timeout=5)
        found=self.request("GET",f"/lots/{lot['id']}")
        self.assertEqual(found["counts"]["inspected"],0)

    def test_thread_persistence_idempotence_and_scope(self):
        lot=self.lot();id=lot["id"];self.member(lot)
        thread_id=str(uuid4());payload={"id":thread_id,"category":"HANDOVER","title":"교대 메모","body":"<script>본문은 문자열</script>"}
        self.request("POST",f"/lots/{id}/threads",201,user=2,json=payload)
        self.request("POST",f"/lots/{id}/threads",201,user=2,json=payload)
        self.request("GET",f"/lots/{id}/threads/{thread_id}/messages",404,user=3)
        reply={"id":str(uuid4()),"body":"확인했습니다."}
        self.request("POST",f"/lots/{id}/threads/{thread_id}/messages",201,json=reply)
        self.request("POST",f"/lots/{id}/threads/{thread_id}/messages",201,json=reply)
        messages=self.request("GET",f"/lots/{id}/threads/{thread_id}/messages")["items"]
        self.assertEqual(len(messages),2)
        self.request("POST",f"/lots/{id}/threads/{thread_id}/messages",409,json={**reply,"body":"다른 내용"})
        self.request("PATCH",f"/lots/{id}/threads/{thread_id}",user=2,json={"resolved":True})
        self.request("POST",f"/lots/{id}/threads/{thread_id}/messages",409,json={"id":str(uuid4()),"body":"종료 후"})
        self.request("PATCH",f"/lots/{id}/threads/{thread_id}",json={"resolved":False})
        self.request("POST",f"/lots/{id}/threads/{thread_id}/messages",201,user=2,json={"id":str(uuid4()),"body":"다시 열림"})
        self.request("POST",f"/lots/{id}/threads",404,user=2,json={"id":str(uuid4()),"category":"REVIEW","title":"잘못된 참조","body":"확인","request_id":str(uuid4())})

if __name__=="__main__":unittest.main()
