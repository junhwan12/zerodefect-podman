import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import inspection_consumer as c


class ConsumerTests(unittest.TestCase):
    def setUp(self):
        self.job = uuid4()
        self.claim = c.Claim(self.job, 1, uuid4(), 7, 'x.png', 'a'*64,
                             'images/x.img', 'champion', 3)
        self.body = json.dumps({'job_id': str(self.job), 'attempt_no': 1}).encode()
        self.db = MagicMock()
        self.conn = self.db.connect_db.return_value.__enter__.return_value
        self.record = {'id': str(self.job), 'user_id': 7}
        self.response = {'id': str(self.job), 'review_required': False}
        self.infer = MagicMock(return_value=(self.record, self.response))

    def test_decode(self):
        self.assertEqual(c.decode_message(self.body), (self.job, 1))

    def test_invalid_message(self):
        for body in (b'[]', b'not json', b'{}', b'x'*4097,
                     json.dumps({'job_id':str(self.job),'attempt_no':True}).encode(),
                     json.dumps({'job_id':str(self.job),'attempt_no':0}).encode()):
            self.assertEqual(c.process_message(self.db, body, self.infer), 'reject')
        self.db.connect_db.assert_not_called()

    def test_claim(self):
        self.conn.execute.return_value.fetchone.return_value = (
            'async','QUEUED',0,3,7,'x.png','a'*64,'images/x.img','champion')
        self.conn.execute.return_value.rowcount = 1
        claim = c.claim_job(self.db, self.job, 1, 300)
        self.assertEqual((claim.job_id, claim.attempt_no, claim.user_id), (self.job,1,7))
        self.assertIn('WHERE job_id = %s FOR UPDATE', self.conn.execute.call_args_list[0].args[0])
        self.assertIn('lease_until', self.conn.execute.call_args_list[1].args[0])

    def test_skip_wrong_state_or_attempt(self):
        for row in (None, ('sync',None,0,3), ('async','PENDING',0,3),
                    ('async','RUNNING',1,3), ('async','COMPLETED',1,3),
                    ('async','QUEUED',1,3)):
            self.conn.reset_mock()
            self.conn.execute.return_value.fetchone.return_value = row
            self.assertIsNone(c.claim_job(self.db,self.job,1,300))
            self.assertEqual(self.conn.execute.call_count,1)

    def test_complete(self):
        self.conn.execute.return_value.fetchone.return_value = (self.job,)
        self.conn.execute.return_value.rowcount = 1
        self.assertTrue(c.complete_job(self.db,self.claim,self.record,self.response))
        self.db.persist_automatic_inference.assert_called_once_with(self.conn,self.record,False)
        query = self.conn.execute.call_args.args[0]
        self.assertIn("status='COMPLETED'",query)
        self.assertIn('claim_token=%s',query)
        self.assertIn('lease_until > clock_timestamp()',query)

    def test_stale_does_not_persist(self):
        self.conn.execute.return_value.fetchone.return_value = None
        self.assertFalse(c.complete_job(self.db,self.claim,self.record,self.response))
        self.db.persist_automatic_inference.assert_not_called()

    def test_expiry_during_write_raises_for_rollback(self):
        self.conn.execute.return_value.fetchone.return_value = (self.job,)
        self.conn.execute.return_value.rowcount = 0
        with self.assertRaises(c.LostClaim):
            c.complete_job(self.db,self.claim,self.record,self.response)
        self.assertIs(self.db.connect_db.return_value.__exit__.call_args.args[0],c.LostClaim)

    def test_retry(self):
        self.conn.execute.return_value.fetchone.return_value = ('due',)
        self.assertEqual(c.fail_job(self.db,self.claim,'OSError',jitter=lambda:0.5),'retry')
        first, second = self.conn.execute.call_args_list
        self.assertEqual(first.args[1][1],10.5)
        self.assertEqual(second.args[1],(self.job,2,'due'))

    def test_permanent_and_exhausted(self):
        self.conn.execute.return_value.rowcount = 1
        self.assertEqual(c.fail_job(self.db,self.claim,'ImageIntegrityError',True),'failed')
        self.assertEqual(self.conn.execute.call_count,1)
        self.conn.reset_mock()
        exhausted = c.Claim(self.job,3,self.claim.token,7,'x.png','a'*64,'images/x.img','champion',3)
        self.assertEqual(c.fail_job(self.db,exhausted,'OSError'),'failed')
        self.assertEqual(self.conn.execute.call_count,1)

    def test_recover(self):
        self.conn.execute.side_effect = [MagicMock(**{'fetchone.return_value':(self.job,1,self.claim.token,3)}),
                                         MagicMock(**{'fetchone.return_value':('due',)}), MagicMock()]
        self.assertEqual(c.recover_one(self.db,jitter=lambda:0),'retry')
        self.assertIn('FOR UPDATE SKIP LOCKED',self.conn.execute.call_args_list[0].args[0])
        self.assertIn('lease_until <= clock_timestamp()',self.conn.execute.call_args_list[1].args[0])
        self.assertEqual(self.conn.execute.call_args_list[2].args[1],(self.job,2,'due'))

    def test_duplicate_skips_inference(self):
        with patch.object(c,'claim_job',return_value=None):
            self.assertEqual(c.process_message(self.db,self.body,self.infer),'ack')
        self.infer.assert_not_called()

    def test_model_error_schedules_retry(self):
        self.infer.side_effect = OSError('not stored in DB')
        with patch.object(c,'claim_job',return_value=self.claim), patch.object(c,'fail_job') as fail:
            self.assertEqual(c.process_message(self.db,self.body,self.infer),'ack')
            fail.assert_called_once_with(self.db,self.claim,'OSError')

    def test_integrity_error_permanent(self):
        self.infer.side_effect = c.ImageIntegrityError('bad hash')
        with patch.object(c,'claim_job',return_value=self.claim), patch.object(c,'fail_job') as fail:
            self.assertEqual(c.process_message(self.db,self.body,self.infer),'ack')
            fail.assert_called_once_with(self.db,self.claim,'ImageIntegrityError',permanent=True)

    def test_db_error_does_not_ack(self):
        conn, channel = MagicMock(), MagicMock()
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(c,'process_message',side_effect=RuntimeError('DB failure')):
            with self.assertRaises(RuntimeError):
                c.handle_delivery(self.db,conn,channel,SimpleNamespace(delivery_tag=2),self.body,self.infer,300,pool)
        channel.basic_ack.assert_not_called()
        channel.basic_reject.assert_not_called()

    def test_ack_or_reject_after_processing(self):
        for decision in ('ack','reject'):
            conn, channel = MagicMock(), MagicMock()
            def process(*args):
                channel.basic_ack.assert_not_called()
                channel.basic_reject.assert_not_called()
                return decision
            with ThreadPoolExecutor(max_workers=1) as pool, patch.object(c,'process_message',side_effect=process):
                c.handle_delivery(self.db,conn,channel,SimpleNamespace(delivery_tag=2),self.body,self.infer,300,pool)
            if decision == 'ack':
                channel.basic_ack.assert_called_once_with(delivery_tag=2)
            else:
                channel.basic_reject.assert_called_once_with(delivery_tag=2,requeue=False)


if __name__ == '__main__':
    unittest.main()
