"""Supplement a refresh with partial, season-scoped Soccer Collector exports."""
import json
import re
from collections import defaultdict


def review_ids(directory, league, season):
    """Chrome adds (1), (2), etc. Never copy labels or browser metadata into reports."""
    ids = set()
    files = rejected = 0
    stem = f'fotmob-review-fixtures-{league}'
    for path in directory.glob(stem + '*.json'):
        if not re.fullmatch(re.escape(stem) + r'(?: \(\d+\))?\.json', path.name):
            continue
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
                raise ValueError
            body = json.loads(path.read_text(encoding='utf-8-sig'))
            if (body['schema'] != 'fotmob-visible-v1' or body['kind'] != 'fixtures'
                    or body['partial'] is not True or body['leagueId'] != str(league)
                    or body['season'] != season.replace('-', '/')
                    or not isinstance(body['fixtures'], list) or not body['fixtures']):
                raise ValueError
            batch = set()
            for row in body['fixtures']:
                mid = row['matchId']
                if (not isinstance(mid, str) or not re.fullmatch('[1-9][0-9]{0,11}', mid)
                        or int(mid) in batch):
                    raise ValueError
                batch.add(int(mid))
            ids.update(batch)
            files += 1
        except (ValueError, KeyError, TypeError, OSError, RecursionError):
            rejected += 1
    return ids, files, rejected


def supplement(directory, competition, season, feeds, records, local_event=None):
    league = competition.fotmob_id
    if not league:
        return
    ids, files, rejected = review_ids(directory, league, season)
    if not files and not rejected:
        return
    record = next((r for r in records if r['provider'] == 'fotmob'), None)
    known = {int(event['id']) for event in feeds.get('fotmob', [])}
    missing = ids - known
    additions = []
    # A visible label does not establish the date, team identities or result.
    # Require a decoded local match and one matching finished baseline fixture.
    if (local_event and record and record['status'] in ('partial', 'missing')
            and competition.kind == 'league' and missing):
        def signature(event):
            return (event['startTimestamp'], *(event[side+'Score']['current'] for side in ('home', 'away')))
        baseline = defaultdict(list)
        for event in feeds.get('sofascore', []):
            if event.get('status', {}).get('type') == 'finished':
                try:
                    baseline[signature(event)].append(event)
                except (KeyError, TypeError):
                    continue
        def same_teams(a, b):
            def names(team):
                return {str(team[k]).strip().casefold() for k in ('name', 'shortName') if team.get(k)}
            return all(names(a[side]) & names(b.get(side) or {}) for side in ('homeTeam', 'awayTeam'))

        occupied = set()
        for event in feeds.get('fotmob', []):
            try:
                occupied.add(signature(event))
            except (KeyError, TypeError):
                continue
        candidates = defaultdict(list)
        for mid in sorted(missing):
            event = local_event(mid, league, int(season[:4]))
            if event is None or event['id'] != mid:
                continue
            key = signature(event)
            if key not in occupied and sum(same_teams(event, e) for e in baseline[key]) == 1:
                candidates[key].append(event)
        additions = [group[0] for group in candidates.values() if len(group) == 1]
        if additions:
            feeds['fotmob'] = [*feeds.get('fotmob', []), *additions]
            record.update(status='partial', fixtures=len(feeds['fotmob']),
                          source=record['source'] + '+local_match_details')
    return dict(files=files, rejected=rejected, visible=len(ids), already_known=len(ids & known),
                added=len(additions), pending_ids=sorted(missing - {e['id'] for e in additions}))
