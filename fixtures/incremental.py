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
    for provider in ('fotmob', 'whoscored'):
        seen = {}
        for row in combined:
            key = str(row.get(provider+'_match_id') or '')
            mid = str(row.get('sofascore_match_id') or '')
            if key and mid and seen.setdefault(key,mid) != mid and (mid in by_id or seen[key] in by_id):
                raise ValueError(f'{provider} match {key} would join two fixtures')
    return combined, corrected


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
