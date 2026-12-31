"""Manual retry uses a fresh API request without dropping an active pause first."""
import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from providers.httpClient import ProviderRequestError
from providers.safeClient import SafeFotMobClient
from providers.transports.fotmob_update import UpdateFotMob


class CooldownTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.session = Mock()
        self.response = self.session.get.return_value
        self.response.status_code = 200
        self.response.headers = {}
        self.response.json.return_value = {'allAvailableSeasons':['2026/2027']}
        self.api = SafeFotMobClient(self.root,'fotmob',session=self.session,min_delay=0,max_delay=0)
        self.api.max_retries = 2
        self.gate = self.api.request_gate
        self.client = Mock(http=self.api)
        self.client.get = self.api.get
        self.fot = UpdateFotMob(self.client,self.root,'USA',retry_pending=True)

    def pause(self,code=403,**values):
        state = dict(status_code=code,blocked_until=time.time()+3600,other='keep',**values)
        self.gate.path.write_text(json.dumps(state))
        return state

    def test_manual_retry_only_and_success(self):
        self.pause()
        with self.assertRaises(ProviderRequestError):
            self.api.seasons(47)
        self.session.get.assert_not_called()
        self.assertEqual(self.fot.seasons(47),['2026/2027'])
        self.session.get.assert_called_once()
        self.assertFalse(self.fot.retry_pending)
        self.assertEqual(self.gate.read(),{'other':'keep'})
        self.assertEqual(self.api.max_retries,2)
        self.assertFalse(self.api.refresh_cache)

    def test_denial_renews_cooldown_once(self):
        state = self.pause(401)
        self.response.status_code = 403
        self.response.headers = {'Retry-After':'7200'}
        for cid in [47,48]:
            with self.assertRaises(ProviderRequestError):
                self.fot.seasons(cid)
        self.session.get.assert_called_once()
        self.assertGreater(self.gate.read()['blocked_until'],state['blocked_until'])
        self.assertGreater(self.gate.read()['server_until'],time.time()+7100)

    def test_rate_limit_and_server_deadline(self):
        for state in [dict(code=429),dict(code=403,server_until=time.time()+60)]:
            expected = self.pause(**state)
            with self.assertRaises(ProviderRequestError):
                self.api.retry_league({'id':47})
            self.assertEqual(self.gate.read(),expected)
        self.session.get.assert_not_called()

    def test_temporary_failure_keeps_existing_pause(self):
        expected = self.pause()
        self.response.status_code = 503
        with self.assertRaises(ProviderRequestError):
            self.fot.seasons(47)
        self.session.get.assert_called_once()
        self.assertEqual(self.gate.read(),expected)
        self.assertIsNone(self.gate._retry_state)
