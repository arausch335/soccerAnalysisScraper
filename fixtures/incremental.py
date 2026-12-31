"""Merge a schedule refresh with the local catalogue by provider identity."""
import csv
from pathlib import Path

from providers.teamProfiles import same_reviewed_team


def read_rows(path):
    if not path.is_file():
        return []
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def merge_rows(output, fresh):
    """Never replace history with a partial season, or erase validated links on a failed feed."""
    old = read_rows(output)
    if not old:
        from concordance.layout import public_root
        from concordance.publication import exists, wide_rows
        if exists(public_root(output.parent)):
            old = wide_rows(public_root(output.parent))
    by_id = {str(r['sofascore_match_id']): r for r in fresh}
    if len(by_id) != len(fresh):
        raise ValueError('Duplicate Sofascore fixture in refresh')
    corrected = []
    retained = []
    for prior in old:
        mid = str(prior.get('sofascore_match_id') or '')
        new = by_id.get(mid)
        if new is None:
            retained.append(prior)
            continue
        profile_changed = False
        for field in ('season', 'sofascore_home_team_id', 'sofascore_away_team_id'):
            if prior.get(field) and new.get(field) and str(new[field]) != str(prior[field]):
                # Keep fresh native IDs. Only explicit same-club profiles can replace a team.
                if field != 'season' and same_reviewed_team('sofascore', prior[field], 'sofascore', new[field]):
                    profile_changed = True
                    continue
                raise ValueError(f'Conflicting fixture {mid} ({field}). Review before updating.')
        if prior.get('status') == 'finished' and new.get('status') != 'finished':
            raise ValueError(f'Finished fixture {mid} regressed. Retaining previous catalogue.')
        if profile_changed or any(str(prior.get(k) or '') != str(new.get(k) if new.get(k) is not None else '')
               for k in ('status','kickoff_utc','home_score','away_score')):
            corrected.append(mid)
        if str(prior.get('has_player_stats')).lower() == 'true':
            new.update(has_player_stats=True, is_scheduled_for_scraping=False)
        for provider in ('fotmob','whoscored','reep'):
            prefix = provider + '_'
            key = prefix + 'match_id'
            if not prior.get(key) or new.get('match_identity_status') == 'conflict':
                continue
            if new.get(key) and str(new[key]) != str(prior[key]):
                if prior.get(prefix+'fixture_check') == 'validated':
                    raise ValueError(f'Conflicting {provider} ID for {mid}. Review before updating.')
                continue
            if not new.get(key) or (prior.get(prefix+'fixture_check') == 'validated'
                                    and new.get(prefix+'fixture_check') != 'validated'):
                new.update({k:v for k,v in prior.items() if k.startswith(prefix) and v != ''})
    combined = retained + fresh
    conflicts = []
    for provider in ('fotmob', 'whoscored'):
        claims = {}
        for row in combined:
            key = str(row.get(provider+'_match_id') or '')
            mid = str(row.get('sofascore_match_id') or '')
            if key:
                claims.setdefault(key, {})[mid] = row
        for key, owners in claims.items():
            if len(owners) > 1 and any(mid in by_id for mid in owners):
                fields = ('competition', 'season', 'kickoff_utc', 'status', 'sofascore_match_id',
                          'sofascore_home_team', 'sofascore_away_team', provider+'_fixture_check')
                fixtures = [dict({k: str(row.get(k) or '') for k in fields}, refreshed=mid in by_id)
                            for mid, row in owners.items()]
                conflicts.append(dict(provider=provider, match_id=key, fixtures=fixtures))
    if conflicts:
        raise DuplicateProviderLinks(conflicts)
    return combined, corrected


class DuplicateProviderLinks(ValueError):
    def __init__(self, conflicts):
        self.conflicts = conflicts
        first = conflicts[0]
        super().__init__(f"{first['provider']} match {first['match_id']} would join two fixtures")


def without_disputes(feeds, conflicts):
    """Filter working copies only. Leave raw schedule checkpoints intact."""
    exclude = {'sofascore': set()}
    for conflict in conflicts:
        exclude.setdefault(conflict['provider'], set()).add(conflict['match_id'])
        exclude['sofascore'].update(row['sofascore_match_id'] for row in conflict['fixtures'])
    return {provider: [event for event in events if str(event['id']) not in exclude.get(provider, ())]
            for provider, events in feeds.items()}


def export_uncontested(snapshots, export, on_conflicts):
    """Retry only pre-publication link collisions. Each retry must remove a baseline ID."""
    while True:
        try:
            return export(snapshots)
        except DuplicateProviderLinks as exc:
            on_conflicts(exc.conflicts)
            smaller = [(comp, year, without_disputes(feeds, exc.conflicts))
                       for comp, year, feeds in snapshots]
            count = sum(len(feeds['sofascore']) for _, _, feeds in smaller)
            if count >= sum(len(feeds['sofascore']) for _, _, feeds in snapshots):
                raise
            if not count:
                raise ValueError('All refreshed fixtures need identity review. Previous catalogue retained.') from exc
            snapshots = smaller


def merge_audit(folder, name, records, refreshed_ids):
    old = read_rows(Path(folder)/(name+'.csv'))
    if name == 'coverage':
        keys = {(r['competition'], r['season'], r['provider']) for r in records}
        old = [r for r in old if (r['competition'],r['season'],r['provider']) not in keys]
    elif name in ('match_ids','issues','team_aliases'):
        field = 'sofascore_id' if name == 'match_ids' else 'sofascore_match_id'
        old = [r for r in old if r.get(field) not in refreshed_ids]
    elif name == 'team_ids':
        keys = {(r['competition'],r['season'],str(r.get('sofascore_id'))) for r in records}
        old = [r for r in old if (r['competition'],r['season'],r.get('sofascore_id')) not in keys]
    return old + records
