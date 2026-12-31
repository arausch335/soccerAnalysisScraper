"""Season-scoped FotMob access. Local mode never constructs a network client."""
import json
import re
from pathlib import Path

from ..events import fotmob_fixture
from ..fotMobClient import FotMobClient
from ..fotMobLoader import FotMobLoader
from ..httpClient import ProviderError, ProviderRequestError


def region(value):
    value = value.strip().upper()
    if not re.fullmatch(r'[A-Z]{3}(?:_[A-Z0-9]{1,3})?', value):
        raise ValueError('Invalid FotMob region. Use a three-letter country and optional region.')
    return value


def _fields(pairs):
    result = {}
    for key, value in pairs:
        name = re.sub('[^a-z0-9]', '', key.lower())
        if (name in {'headers','requestheaders','responseheaders','xmas','sessionid','apikey',
                     'authorization','proxyauthorization','password','secret','request','log'}
                or 'cookie' in name or name.endswith('token') or name.startswith('turnstile')):
            raise ValueError('Unexpected browser metadata')
        result[key] = value
    return result


class UpdateFotMob(FotMobClient):
    refresh_cache = False

    def __init__(self, client, directory, country, *, retry_pending=False):
        self.retry_pending = retry_pending and client is not None
        self.client = client
        self.directory = Path(directory)
        self.country = region(country)
        self.paused = None
        self.latest = None

    @property
    def network_requests(self):
        return getattr(self.client, 'network_requests', 0)

    @property
    def waiting_seconds(self):
        return getattr(self.client, 'waiting_seconds', 0)

    @property
    def requires_manual_attention(self):
        return getattr(self.client, 'requires_manual_attention', False)

    def _read(self, name):
        try:
            path = self.directory / name
            if path.is_symlink() or path.stat().st_size > 32 * 1024 * 1024:
                raise ValueError
            body = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_fields)
            if not isinstance(body, dict):
                raise ValueError
            return body
        except (OSError, ValueError, RecursionError):
            raise ProviderError(f'FotMob local file missing or invalid: {name}') from None

    def _get(self, endpoint, params=None):
        if self.paused:
            raise ProviderRequestError('FotMob paused for this run', status_code=self.paused)
        if self.client is None:
            if endpoint == 'leagues':
                cid = int(params['id'])
                body = self._read(f'league-{cid}.json')
                details = body.get('details') or {}
                if not isinstance(details, dict) or str(details.get('id')) != str(cid):
                    raise ProviderError('FotMob league ID missing or incorrect')
                return body
            if endpoint != 'matchDetails':
                raise ProviderError('Unsupported local FotMob resource')
            mid = int(params['matchId'])
            body = self._read(f'match-{mid}.json')
            try:
                clean = {key: body[key] for key in ('general','header','content')}
                clean['content'] = {k:v for k,v in clean['content'].items()
                                    if k in ('lineup','playerStats','shotmap','stats')}
                decoded = FotMobLoader().decode(clean)
                if decoded['event']['id'] != mid:
                    raise ValueError
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError):
                raise ProviderError(f'Invalid FotMob match body for {mid}') from None
            return clean
        self.client.refresh_cache = self.refresh_cache
        try:
            if endpoint == 'leagues' and self.retry_pending:
                self.retry_pending = False
                print('FotMob: checking API access once with a fresh league request.', flush=True)
                body = self.client.http.retry_league(params)
                print('FotMob: league access confirmed.', flush=True)
                return body
            return self.client.get(endpoint, params)
        except ProviderRequestError as exc:
            if exc.status_code in (401, 403, 429):
                self.paused = exc.status_code
                raise ProviderRequestError(f'FotMob HTTP {self.paused}', status_code=self.paused) from None
            raise

    def review_event(self, mid, league, start):
        """Only native, finished local matches can supplement a partial schedule."""
        if self.client is not None or not (self.directory / f'match-{mid}.json').is_file():
            return None
        from fixtures.dataset import _validate
        try:
            body = self._get('matchDetails', {'matchId': mid})
            general = body['general']
            if str(general.get('parentLeagueId') or general.get('leagueId')) != str(league):
                return None
            event = FotMobLoader().decode(body)['event']
            _validate([event], 'fotmob')
            event.update(tournament={'qualificationOrPreliminary': False, 'uniqueTournament': {'id': league}},
                         season={'id': start}, roundInfo={'round': None, 'name': None})
            return event
        except (ProviderError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, OSError):
            return None

    def season_events(self, competition_id, season):
        rows = super().season_events(competition_id, season)
        if self.client is None:
            try:
                seen = set()
                for row in rows:
                    fixture = fotmob_fixture(row)
                    if fixture['id'] in seen or not isinstance(row['status'].get('reason') or {}, dict):
                        raise ValueError
                    seen.add(fixture['id'])
                if not seen:
                    raise ValueError
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
                raise ProviderError('Invalid or duplicate fixture in local FotMob schedule') from None
        return rows

    def league(self, competition_id, season=None):
        # Discovery usually includes the requested schedule. Reuse only an exact match.
        if season is not None and self.latest and self.latest[0] == competition_id:
            body = self.latest[1]
            if (body.get('overview', {}).get('selectedSeason') == season
                    and body.get('fixtures', {}).get('allMatches')):
                return body
        params = {'id': competition_id, 'ccode3': self.country}
        if season is not None:
            params['season'] = season
        body = self.get('leagues', params)
        if (not isinstance(body, dict) or not isinstance(body.get('allAvailableSeasons'), list)
                or not all(isinstance(s, str) for s in body['allAvailableSeasons'])):
            raise ProviderError('FotMob league response has no valid season directory')
        if not isinstance(body.get('overview', {}), dict) or not isinstance(body.get('fixtures', {}), dict):
            raise ProviderError('Invalid FotMob league response')
        if season is None:
            self.latest = (competition_id, body)
        return body
