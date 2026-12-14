import unittest
from dataclasses import replace
from unittest.mock import Mock
from authorization import Scope, Resource, allows, load_scope, SCOPE_SQL


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.owner = Scope(1, 10, 'USER', False, frozenset({20}), frozenset({30}))
        self.peer = replace(self.owner, user_id=2)
        self.manager = replace(self.peer, role='MANAGER')
        self.admin = Scope(3, platform_admin=True)
        self.record = Resource(10, 1, 20, 30)

    def test_default_deny(self):
        self.assertFalse(allows(self.manager, 'inspection.delete', self.record))
        self.assertFalse(allows(self.admin, 'unknown'))
        self.assertFalse(allows(self.owner, 'chat.read'))

    def test_tenant_boundary_all_visibilities(self):
        other = replace(self.manager, organization_id=11, platform_admin=True)
        for visibility in ('PRIVATE','MANAGER','LINE','TEAM','ORGANIZATION'):
            self.assertFalse(allows(other, 'chat.read', replace(self.record, visibility=visibility)))
        self.assertFalse(allows(other, 'inspection.read', self.record))
        self.assertFalse(allows(Scope(1), 'chat.read', self.record))

    def test_private_chat(self):
        self.assertTrue(allows(self.owner, 'chat.read', self.record))
        for actor in (self.peer, self.manager, self.admin, replace(self.manager, platform_admin=True)):
            self.assertFalse(allows(actor, 'chat.read', self.record))

    def test_platform_management_separate(self):
        self.assertTrue(allows(self.admin, 'platform.manage'))
        self.assertFalse(allows(self.manager, 'platform.manage'))
        self.assertFalse(allows(self.admin, 'platform.manage', self.record))
        self.assertFalse(allows(self.admin, 'inspection.read', self.record))

    def test_manager_visibility(self):
        r = replace(self.record, visibility='MANAGER')
        self.assertTrue(allows(self.owner, 'chat.read', r))
        self.assertTrue(allows(self.manager, 'chat.read', r))
        self.assertFalse(allows(self.peer, 'chat.read', r))
        self.assertFalse(allows(replace(self.manager, team_ids=frozenset()), 'chat.read', r))
        self.assertFalse(allows(self.manager, 'chat.read', replace(r, team_id=None, line_id=None)))

    def test_line_and_team_visibility(self):
        for visibility, attribute in (('LINE','line_ids'), ('TEAM','team_ids')):
            r = replace(self.record, visibility=visibility)
            self.assertTrue(allows(self.peer, 'chat.read', r))
            self.assertFalse(allows(replace(self.peer, **{attribute:frozenset()}), 'chat.read', r))
        self.assertFalse(allows(self.owner, 'chat.read', replace(self.record, visibility='LINE', line_id=None)))
        self.assertFalse(allows(self.owner, 'chat.read', replace(self.record, visibility='TEAM', team_id=None)))

    def test_organization_visibility(self):
        r = replace(self.record, visibility='ORGANIZATION')
        self.assertTrue(allows(Scope(9, 10, 'USER'), 'chat.read', r))
        self.assertFalse(allows(self.admin, 'chat.read', r))
        self.assertFalse(allows(self.owner, 'chat.read', replace(r, visibility='UNKNOWN')))

    def test_official_reads(self):
        for action in ('inspection.read','work_log.official.read'):
            self.assertTrue(allows(self.owner, action, self.record))
            self.assertTrue(allows(self.manager, action, self.record))
            self.assertFalse(allows(self.peer, action, self.record))
            self.assertFalse(allows(replace(self.manager, line_ids=frozenset()), action, self.record))
            self.assertFalse(allows(replace(self.owner, team_ids=frozenset()), action, self.record))
            self.assertFalse(allows(self.manager, action, replace(self.record,line_id=None)))

    def test_scope_loader(self):
        conn = Mock()
        fetch = conn.execute.return_value.fetchone
        fetch.return_value = (False, 'MANAGER', [20], [30])
        self.assertEqual(load_scope(conn, 2, 10), self.manager)
        conn.execute.assert_called_once_with(SCOPE_SQL, (10,2))
        fetch.return_value = (True,None,[],[])
        self.assertEqual(load_scope(conn,3,10), self.admin)
        fetch.return_value = (False,'admin',[],[])
        self.assertEqual(load_scope(conn,2,10), Scope(2))
        fetch.return_value = None
        self.assertEqual(load_scope(conn,99,10), Scope(99))


if __name__ == '__main__':
    unittest.main()
