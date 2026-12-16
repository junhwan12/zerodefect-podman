"""No production data: only LOT_TEST_DSN with the explicit test marker."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from fastapi import HTTPException
from psycopg.types.json import Jsonb
import test_lot_operations as existing
from folder_ingestion import candidates,read_stable,process_file,install_folder_routes

@unittest.skipUnless(os.getenv("LOT_TEST_DSN"), "일회성 DB의 LOT_TEST_DSN 필요")
class FolderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing.LotIntegrationTests.setUpClass.__func__(cls)
        # Routes added before creating a fresh client.
        from fastapi import Header
        from fastapi.testclient import TestClient
        def user(x_test_user:int=Header(default=1)):return x_test_user,'admin' if x_test_user!=2 else 'worker'
        install_folder_routes(cls.client.app,cls.db,user)
        cls.client=TestClient(cls.client.app)
    request=existing.LotIntegrationTests.request
    lot=existing.LotIntegrationTests.lot
    member=existing.LotIntegrationTests.member
    def setUp(self):
        self.root=Path(tempfile.mkdtemp());self.env=patch.dict(os.environ,FOLDER_INPUT_ROOT=str(self.root),FOLDER_WATCH_ENABLED='true');self.env.start()
        self.addCleanup(self.env.stop)
        self.item=self.lot()
        with self.db.connect_db() as c:
            org=c.execute('INSERT INTO organizations(code,name) VALUES(%s,%s) RETURNING id',(str(uuid4()),'test')).fetchone()[0]
            line=c.execute('INSERT INTO production_lines(organization_id,code,name) VALUES(%s,%s,%s) RETURNING id',(org,str(uuid4()),'test')).fetchone()[0]
            c.execute('UPDATE production_lots SET line_id=%s WHERE id=%s',(line,self.item['id']))
        self.source=self.request('POST',f"/lots/{self.item['id']}/folder-sources",201)
        self.source['role']='admin'
        self.file=self.root/self.source['id']/'sample.png';self.file.write_bytes(b'image')
    def batch(self):
        seen={};self.assertEqual(candidates(self.root,[self.source],seen,0),[])
        return candidates(self.root,[self.source],seen,6)[0]
    async def predict(self,background,file,model,user,*,automation_conn,lot_id):
        from lot_management import require_lot
        require_lot(automation_conn,lot_id,user[0],writable=True)
        record={'id':str(uuid4()),'user_id':user[0],'lot_id':str(lot_id),'filename':file.filename,
            'model_choice':'champion','prediction':'normal','total_latency_ms':1,'classifier':None,
            'detector':{'model_name':'models:/Zero-Defects/1','anomaly_score':.1,'is_defect':False,'latency_ms':1}}
        self.db.insert_inference(automation_conn,record)
        return {'id':record['id'],'review_required':False}
    def test_file_stability_symlinks_and_copy_identity(self):
        source,name,sig=self.batch()
        self.assertEqual(read_stable(self.root,source['id'],name,sig),b'image')
        self.file.write_bytes(b'changed')
        with self.assertRaises(ValueError):read_stable(self.root,source['id'],name,sig)
        self.file.unlink();self.file.symlink_to('/etc/passwd')
        self.assertEqual(candidates(self.root,[self.source],{},100),[])
    def test_restart_deduplication_and_new_filename(self):
        source,name,sig=self.batch()
        for _ in range(2):asyncio.run(process_file(self.db,self.predict,self.root,source,name,sig))
        with self.db.connect_db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM inference_requests WHERE lot_id=%s',(self.item['id'],)).fetchone()[0],1)
        source_data = self.request('GET', f"/lots/{self.item['id']}/folder-sources")['items'][0]
        self.assertEqual(source_data['counts'], {'completed': 1, 'review': 0, 'failed': 0})
        self.assertEqual(source_data['last_processed_at'], source_data['jobs'][0]['updated_at'])
        self.assertTrue(source_data['jobs'][0]['request_id'])
        copy=self.file.with_name('copy.png');copy.write_bytes(b'image');seen={};candidates(self.root,[source],seen,0)
        for src,name,sig in candidates(self.root,[source],seen,6):asyncio.run(process_file(self.db,self.predict,self.root,src,name,sig))
        with self.db.connect_db() as c:self.assertEqual(c.execute('SELECT count(*) FROM inference_requests WHERE lot_id=%s',(self.item['id'],)).fetchone()[0],2)
    def test_failure_rolls_back_result_and_manual_retry(self):
        source,name,sig=self.batch()
        async def failing(*a,**kw):
            await self.predict(*a,**kw)
            raise HTTPException(503,'시험 실패')
        asyncio.run(process_file(self.db,failing,self.root,source,name,sig))
        with self.db.connect_db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM inference_requests WHERE lot_id=%s',(self.item['id'],)).fetchone()[0],0)
            self.assertEqual(c.execute('SELECT status FROM folder_jobs WHERE source_id=%s',(source['id'],)).fetchone()[0],'FAILED')
        self.request('POST',f"/lots/{self.item['id']}/folder-sources/{source['id']}/retry")
        asyncio.run(process_file(self.db,self.predict,self.root,source,name,sig))
        with self.db.connect_db() as c:self.assertEqual(c.execute('SELECT status FROM folder_jobs WHERE source_id=%s',(source['id'],)).fetchone()[0],'COMPLETED')
    def test_membership_revoked_before_ingestion(self):
        self.request('PUT',f"/lots/{self.item['id']}/members",json={'email':'user3@example.invalid','role':'MANAGER','active':True})
        source=self.request('POST',f"/lots/{self.item['id']}/folder-sources",201,user=3);source['role']='admin'
        image=self.root/source['id']/'capture.png';image.write_bytes(b'image')
        seen={};candidates(self.root,[source],seen,0);src,name,sig=candidates(self.root,[source],seen,6)[0]
        self.request('PUT',f"/lots/{self.item['id']}/members",json={'email':'user3@example.invalid','role':'MANAGER','active':False})
        asyncio.run(process_file(self.db,self.predict,self.root,src,name,sig))
        with self.db.connect_db() as c:self.assertEqual(c.execute('SELECT count(*) FROM inference_requests WHERE lot_id=%s',(self.item['id'],)).fetchone()[0],0)

    def test_closed_lot_and_unassigned_user_denied(self):
        self.request('GET',f"/lots/{self.item['id']}/folder-sources",404,user=2)
        source,name,sig=self.batch()
        with self.db.connect_db() as c:c.execute("UPDATE production_lots SET state='CLOSED' WHERE id=%s",(self.item['id'],))
        asyncio.run(process_file(self.db,self.predict,self.root,source,name,sig))
        with self.db.connect_db() as c:self.assertEqual(c.execute('SELECT count(*) FROM inference_requests WHERE lot_id=%s',(self.item['id'],)).fetchone()[0],0)

    def test_final_failure_copy_and_retries(self):
        async def failing(*args, **kwargs):
            raise HTTPException(503,'시험 실패')
        source,name,sig = self.batch()
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,INSPECTION_IMAGE_ROOT=root):
            for attempt in range(1,6):
                asyncio.run(process_file(self.db,failing,self.root,source,name,sig))
                with self.db.connect_db() as conn:
                    job,tries,retry,ref=conn.execute("""
                        SELECT id,attempts,next_retry_at,response->>'failure_copy_id'
                        FROM folder_jobs WHERE source_id=%s""",(source['id'],)).fetchone()
                    self.assertEqual(tries,attempt)
                    if attempt < 5:
                        self.assertIsNotNone(retry)
                        self.assertIsNone(ref)
                        conn.execute('UPDATE folder_jobs SET next_retry_at=now() WHERE id=%s',(job,))
            self.assertIsNone(retry)
            self.assertEqual(ref,str(job))
            self.assertEqual(next((Path(root)/'images').glob('*.img')).read_bytes(),b'image')
            self.assertTrue(self.file.exists())
