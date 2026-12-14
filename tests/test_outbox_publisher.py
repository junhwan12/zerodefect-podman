import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from outbox_publisher import RabbitPublisher, publish_one


class Connection:
    def __init__(self, db):
        self.db = db
        self.state = copy.deepcopy(db.state)
    def __enter__(self):
        return self
    def __exit__(self, kind, value, tb):
        if kind is None:
            if self.db.fail_commit:
                raise OSError('simulated commit failure')
            self.db.state = self.state
    def execute(self, sql, args=()):
        if sql.startswith('SET LOCAL'):
            return
        if 'SELECT o.id' in sql:
            assert 'FOR UPDATE OF o, j SKIP LOCKED' in sql
            assert 'o.attempt_no = j.attempt_count + 1' in sql
            s = self.state
            row = None if s['published'] or s['deferred'] or s['status'] not in ('PENDING','RETRY_WAIT') else (1, self.db.job, s['attempt'] + 1, s['calls'])
            return SimpleNamespace(fetchone=lambda: row)
        if sql.startswith('UPDATE inspection_jobs'):
            if self.db.fail_update:
                return SimpleNamespace(rowcount=0)
            self.state.update(status='QUEUED', next_retry=None)
        elif 'SET published_at' in sql:
            self.state.update(published=True, calls=self.state['calls']+1, error=None)
        elif 'SET publish_attempts' in sql:
            self.state.update(deferred=True, calls=self.state['calls']+1, delay=args[0], error=args[1])
        else:
            raise AssertionError(sql)
        return SimpleNamespace(rowcount=1)


class Database:
    def __init__(self):
        self.job = uuid4()
        self.state = dict(status='PENDING', published=False, deferred=False, calls=0, attempt=0, error=None, next_retry=None)
        self.fail_commit = self.fail_update = False
    def connect_db(self):
        return Connection(self)


class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.publish = Mock()
    def test_success(self):
        self.assertEqual(publish_one(self.db,self.publish),'published')
        self.publish.assert_called_once_with(self.db.job,1)
        self.assertTrue(self.db.state['published'])
        self.assertEqual(self.db.state['status'],'QUEUED')
        self.assertEqual(self.db.state['attempt'],0)
        self.assertEqual(self.db.state['calls'],1)
    def test_no_repeat_after_success(self):
        publish_one(self.db,self.publish)
        self.assertEqual(publish_one(self.db,self.publish),'idle')
        self.publish.assert_called_once()
    def test_defer_on_failure(self):
        self.publish.side_effect = OSError('secret')
        self.assertEqual(publish_one(self.db,self.publish,lambda:0.5),'deferred')
        self.assertFalse(self.db.state['published'])
        self.assertEqual(self.db.state['status'],'PENDING')
        self.assertEqual(self.db.state['error'],'OSError')
        self.assertEqual(self.db.state['delay'],2.5)
        self.assertEqual(self.db.state['attempt'],0)
    def test_retry_after_delay(self):
        self.publish.side_effect = OSError()
        publish_one(self.db,self.publish)
        self.assertEqual(publish_one(self.db,self.publish),'idle')
        self.db.state['deferred']=False
        self.publish.side_effect=None
        self.assertEqual(publish_one(self.db,self.publish),'published')
        self.assertEqual(self.db.state['calls'],2)
    def test_commit_failure_redelivery(self):
        self.db.fail_commit=True
        with self.assertRaises(OSError):
            publish_one(self.db,self.publish)
        self.assertFalse(self.db.state['published'])
        self.assertEqual(self.db.state['status'],'PENDING')
        self.db.fail_commit=False
        self.assertEqual(publish_one(self.db,self.publish),'published')
        self.assertEqual(self.publish.call_count,2)
        self.assertEqual(self.publish.call_args_list[0],self.publish.call_args_list[1])
    def test_job_update_failure(self):
        self.db.fail_update=True
        with self.assertRaises(RuntimeError):
            publish_one(self.db,self.publish)
        self.assertFalse(self.db.state['published'])
    def test_retry_attempt(self):
        self.db.state.update(status='RETRY_WAIT',attempt=1,next_retry='due')
        self.assertEqual(publish_one(self.db,self.publish),'published')
        self.publish.assert_called_once_with(self.db.job,2)
        self.assertIsNone(self.db.state['next_retry'])
        self.assertEqual(self.db.state['attempt'],1)
    def test_ineligible_job(self):
        self.db.state['status']='COMPLETED'
        self.assertEqual(publish_one(self.db,self.publish),'idle')
        self.publish.assert_not_called()


class RabbitTests(unittest.TestCase):
    def setUp(self):
        self.pika=Mock()
        self.channel=self.pika.BlockingConnection.return_value.channel.return_value
        self.publisher=RabbitPublisher(self.pika,'amqp://test','ex','q','key','classic')
    def test_confirm_mandatory_persistent(self):
        job=uuid4()
        self.publisher.publish(job,2)
        self.channel.confirm_delivery.assert_called_once_with()
        self.channel.exchange_declare.assert_called_once_with(exchange='ex',exchange_type='direct',durable=True)
        self.channel.queue_declare.assert_called_once_with(queue='q',durable=True,arguments={'x-queue-type':'classic'})
        self.channel.queue_bind.assert_called_once_with(exchange='ex',queue='q',routing_key='key')
        props=self.pika.BasicProperties.call_args.kwargs
        self.assertEqual(props['delivery_mode'],2)
        self.assertEqual(props['message_id'],f'{job}:2')
        args=self.channel.basic_publish.call_args.kwargs
        self.assertTrue(args['mandatory'])
        self.assertEqual(json.loads(args['body']),{'job_id':str(job),'attempt_no':2})
    def test_publish_failure_resets(self):
        self.channel.basic_publish.side_effect=OSError()
        with self.assertRaises(OSError):
            self.publisher.publish(uuid4(),1)
        self.assertIsNone(self.publisher.connection)
        self.assertIsNone(self.publisher.channel)
    def test_invalid_config(self):
        with self.assertRaises(ValueError):
            RabbitPublisher(self.pika,'','ex','q','key','classic')
        with self.assertRaises(ValueError):
            RabbitPublisher(self.pika,'amqp://test','ex','q','key','invalid')
