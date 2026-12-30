"""Offline account-binding regressions; no live provider mismatch is claimed."""
from copy import deepcopy
from types import SimpleNamespace
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.app import auth_api
from backend.app.auth_provider import AuthSettings
from backend.app.identity import IdentityStore
from backend.app.workspaces import StorageError


class AccountRows:
    """Storage operations used by the real IdentityStore in these offline tests."""
    def __init__(self):
        self.rows = {}

    def create_index(self, *args, **kwargs):
        pass

    @staticmethod
    def matches(row, query):
        for key, value in query.items():
            actual = row.get(key)
            if isinstance(value, dict):
                if '$in' in value and actual not in value['$in']:
                    return False
                if '$ne' in value and actual == value['$ne']:
                    return False
            elif actual != value:
                return False
        return True

    def find_one(self, query, *args, **kwargs):
        return next((deepcopy(row) for row in self.rows.values() if self.matches(row, query)), None)

    def insert_one(self, row):
        self.rows[row['_id']] = deepcopy(row)

    def update_one(self, query, update, upsert=False):
        row = next((row for row in self.rows.values() if self.matches(row, query)), None)
        matched = row is not None
        if row is None and upsert:
            row = {'_id': query['_id'], **deepcopy(update.get('$setOnInsert', {}))}
            self.rows[row['_id']] = row
        if row is not None:
            row.update(deepcopy(update.get('$set', {})))
        return SimpleNamespace(matched_count=int(matched))

    def delete_one(self, query):
        row = self.find_one(query)
        if row:
            del self.rows[row['_id']]

    def delete_many(self, query):
        for ident, row in list(self.rows.items()):
            if self.matches(row, query):
                del self.rows[ident]


class FixtureProvider:
    def __init__(self):
        self.config = AuthSettings('example.auth0.com', 'fixture', 'fixture', 'fixture', 'fixture')
        self.calls = []
        self.response = {'user_id': 'auth0|a', 'email': 'same@example.invalid', 'email_verified': True}

    def profile(self, subject):
        self.calls.append(subject)
        return deepcopy(self.response)


class AccountBindingTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'PDW_RUNTIME': 'local', 'PDW_AUTH_MODE': 'auth0',
            'PDW_LOCAL_STORAGE': '1', 'PDW_APP_ORIGIN': 'http://127.0.0.1:5173',
            'PDW_CONTROL_JOURNAL_ENABLED': '0'})
        env.start()
        self.addCleanup(env.stop)
        clock = patch('backend.app.identity.time.time', return_value=1_800_000_000)
        clock.start()
        self.addCleanup(clock.stop)
        self.db = SimpleNamespace(**{name: AccountRows() for name in
            ('users', 'deletion_ledger', 'app_sessions', 'login_flows', 'auth_limits', 'control_journal_state')})
        self.store = IdentityStore(self.db)
        self.source = FixtureProvider()
        self.token = self.sign_in()
        self.owner = self.store.session(self.token)[1]['_id']

    def sign_in(self, subject='auth0|a', issuer='https://example.auth0.com/', email='same@example.invalid'):
        return self.store.create_session(issuer, subject, email, True, 1_800_000_000)

    def request(self, token=None):
        value = self.token if token is None else token
        return Request({'type': 'http', 'method': 'GET', 'path': '/',
            'client': ('testclient', 1234), 'headers': [(b'cookie', ('pdw_session=' + value).encode())]})

    def checked(self):
        return auth_api.checked_session(self.request(), self.store, self.source)

    def test_matching_issuer_preserves_the_authenticated_account_owner(self):
        record, user = self.checked()
        self.assertEqual(self.owner, record['owner_id'])
        self.assertEqual(self.owner, user['_id'])
        self.assertEqual(['auth0|a'], self.source.calls)
        self.assertTrue(user['email_verified'])
        with patch.object(auth_api, 'identity_store', return_value=self.store), \
                patch.object(auth_api, 'provider', return_value=self.source):
            self.assertEqual(self.owner, auth_api.current_owner(self.request()))

    def test_changed_issuer_same_subject_revokes_only_presented_session_before_profile_read(self):
        other_token = self.sign_in(subject='auth0|b')
        before = deepcopy(self.db.users.rows)
        self.source.config = AuthSettings('other.auth0.com', 'fixture', 'fixture', 'fixture', 'fixture')
        with self.assertRaises(StorageError) as raised:
            self.checked()
        self.assertEqual((401, 'session_revoked'), (raised.exception.status, raised.exception.code))
        self.assertEqual([], self.source.calls)
        self.assertEqual(before, self.db.users.rows)
        with self.assertRaises(StorageError):
            self.store.session(self.token)
        self.assertNotEqual(self.owner, self.store.session(other_token)[1]['_id'])

    def test_missing_or_inexact_stored_issuer_cannot_refresh_or_mutate_an_account(self):
        for issuer in (None, '', 'https://example.auth0.com', 'https://EXAMPLE.auth0.com/'):
            with self.subTest(issuer=issuer):
                self.token = self.sign_in()
                if issuer is None:
                    self.db.users.rows[self.owner].pop('issuer')
                else:
                    self.db.users.rows[self.owner]['issuer'] = issuer
                before = deepcopy(self.db.users.rows)
                with self.assertRaises(StorageError) as raised:
                    self.checked()
                self.assertEqual('session_revoked', raised.exception.code)
                self.assertEqual([], self.source.calls)
                self.assertEqual(before, self.db.users.rows)
                with self.assertRaises(StorageError):
                    self.store.session(self.token)
                self.db.users.rows[self.owner]['issuer'] = 'https://example.auth0.com/'

    def test_foreign_profile_subject_revokes_access_without_rebinding_the_account(self):
        before = deepcopy(self.db.users.rows)
        self.source.response['user_id'] = 'auth0|other'
        with self.assertRaises(StorageError) as raised:
            self.checked()
        self.assertEqual('session_revoked', raised.exception.code)
        self.assertEqual(before, self.db.users.rows)
        with self.assertRaises(StorageError):
            self.store.session(self.token)

    def test_email_change_and_new_session_keep_the_same_account_owner(self):
        self.source.response['email'] = 'changed@example.invalid'
        self.assertEqual(self.owner, self.checked()[1]['_id'])
        self.assertEqual('changed@example.invalid', self.db.users.rows[self.owner]['email'])
        self.store.revoke(self.token)
        fresh = self.sign_in(email='changed@example.invalid')
        self.assertNotEqual(self.token, fresh)
        self.assertEqual(self.owner, self.store.session(fresh)[1]['_id'])
        self.assertEqual(1, len(self.db.users.rows))

    def test_equal_email_never_merges_other_subject_or_issuer_owners(self):
        other_subject = self.sign_in(subject='auth0|b')
        other_issuer = self.sign_in(issuer='https://other.auth0.com/')
        owners = {self.owner, self.store.session(other_subject)[1]['_id'], self.store.session(other_issuer)[1]['_id']}
        self.assertEqual(3, len(owners))
        self.assertEqual(3, len(self.db.users.rows))

    def test_session_status_clears_rejected_cookie_and_does_not_return_an_identity(self):
        self.source.config = AuthSettings('other.auth0.com', 'fixture', 'fixture', 'fixture', 'fixture')
        before = deepcopy(self.db.users.rows)
        app = FastAPI()
        auth_api.install_auth(app)
        with patch.object(auth_api, 'identity_store', return_value=self.store), \
                patch.object(auth_api, 'provider', return_value=self.source), TestClient(app) as client:
            client.cookies.set('pdw_session', self.token, domain='testserver.local', path='/')
            result = client.get('/api/v1/auth/session')
            self.assertEqual(401, result.status_code)
            self.assertEqual('session_revoked', result.json()['code'])
            self.assertNotIn('user', result.json())
            self.assertIn('Max-Age=0', result.headers['set-cookie'])
            self.assertFalse(client.get('/api/v1/auth/session').json()['authenticated'])
        self.assertEqual([], self.source.calls)
        self.assertEqual(before, self.db.users.rows)


if __name__ == '__main__':
    unittest.main()
