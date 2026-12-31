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
        if not re.fullmatch(re.escape(stem) + r'(?: \(\d+\)|-rounds(?:-partial)?)?\.json', path.name):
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


def collect_rounds(client, directory, competition, season, write, progress):
    """Use the shared, paced extension bridge. Commit only consecutive, distinct rounds."""
    league = str(competition.fotmob_id)
    selected = season.replace('-', '/')
    directory.mkdir(parents=True, exist_ok=True)
    stem = f'fotmob-review-fixtures-{league}-rounds'
    partial = directory / (stem + '-partial.json')
    final = directory / (stem + '.json')

    def request(step, **extra):
        data = client.get('fixtureRounds', dict(id=league, country=competition.country,
                                                 season=selected, step=step, **extra))
        if not isinstance(data, dict):
            raise ValueError('Missing round response')
        return data

    request('start')
    for _ in range(10):
        menu = request('prepare')
        if not menu.get('moving'):
            break
    total = menu.get('total')
    if type(total) is not int or not 1 <= total <= 100:
        raise ValueError('No valid numbered FotMob round menu')
    output = dict(schema='fotmob-visible-v1', kind='fixtures', leagueId=league, season=selected,
                  partial=True, totalRounds=total, fixtures=[])
    seen = set()
    for number in range(1, total + 1):
        page = request('read' if number == 1 else 'next', round=number, total=total)
        batch = page.get('fixtures')
        if (page.get('round') != number or page.get('leagueId') != league
                or page.get('season') != selected or not isinstance(batch, list) or not batch):
            raise ValueError(f'Wrong or empty FotMob round {number}')
        for row in batch:
            mid = row.get('matchId') if isinstance(row, dict) else None
            if (not isinstance(mid, str) or not re.fullmatch('[1-9][0-9]{0,11}', mid)
                    or mid in seen or row.get('round') != number or not isinstance(row.get('label'), str)):
                raise ValueError(f'Invalid or repeated fixture at FotMob round {number}')
            seen.add(mid)
            output['fixtures'].append(dict(matchId=mid, round=number, label=row['label'][:150],
                                           time=row.get('time')))
        output['roundsRead'] = number
        write(partial, output)
        progress(number, total, len(seen))
    write(final, output)
    partial.unlink(missing_ok=True)
    return final
