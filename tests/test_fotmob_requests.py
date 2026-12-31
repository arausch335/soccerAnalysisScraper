"""Verify request policy with injected transports and no external traffic."""
import unittest
from unittest.mock import Mock

from providers.fotMobClient import FotMobClient
from providers.httpClient import HttpClient, ProviderError, ProviderRequestError
from providers.transports.fotmob import FotMobTransport


class FotMobRequests(unittest.TestCase):
    def test_headers_are_scoped_to_fotmob_and_refresh(self):
        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {'allAvailableSeasons':['2026/2027']}
        fot = FotMobClient(session=session, min_delay=0, max_delay=0)
        for refresh in (False, True, False):
            fot.refresh_cache = refresh
            fot.seasons(47)
            expected = {'Accept':'*/*', 'Priority':'u=1, i'}
            if refresh:
                expected.update({'Cache-Control':'no-cache','Pragma':'no-cache'})
            self.assertEqual(session.get.call_args.kwargs['headers'], expected)
        HttpClient(session=session).get('other')
        self.assertNotIn('headers', session.get.call_args.kwargs)

    def test_extension_is_only_used_for_one_failed_lookup(self):
        api, extension = Mock(), Mock()
        api.get.side_effect = [ProviderError('Temporary error'), {'source':'api'}]
        extension.get.return_value = {'source':'extension'}
        fot = FotMobTransport('.', http=api, extension=extension, report=Mock())
        self.assertEqual(fot.get('leagues', {'id':47})['source'], 'extension')
        self.assertEqual(fot.get('leagues', {'id':48})['source'], 'api')
        self.assertEqual(api.get.call_count, 2)
        extension.get.assert_called_once_with('leagues', {'id':47})
        self.assertEqual(fot.active, 'http')

    def test_no_fallback_during_denials_cooldowns_or_offline(self):
        for code, blocked, offline in [(401,False,False),(403,False,False),(429,False,False),
                                       (503,True,False),(None,False,True)]:
            with self.subTest(code=code):
                api, extension = Mock(), Mock()
                api.request_gate.is_blocked = blocked
                api.get.side_effect = ProviderRequestError('Unavailable', status_code=code)
                fot = FotMobTransport('.', http=api, extension=extension, offline=offline)
                with self.assertRaises(ProviderRequestError):
                    fot.get('leagues', {'id':47})
                extension.get.assert_not_called()
