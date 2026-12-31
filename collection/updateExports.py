"""Add new provider files to local analysis inputs, retaining other seasons."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from filelock import FileLock
from providers.cache import ResponseCache
from providers.transports.sofascore_payloads import validate_payload
from storage.pandasStore import atomic_json, atomic_replace
from .coverage import who_valid
from .whoScoredData import LEGACY_SUBTREES

EVENTS = 'soccer-raw-events-dataset-v1'
MAPS = 'soccer-sofascore-maps-v1'


def describe(saved, provider):
    key = saved.get('key', '')
    body = saved.get('payload') or {}
    if saved.get('provider') != provider:
        return None
    if provider == 'whoscored':
        match = re.fullmatch(r'match/([1-9]\d*)', key)
        if not match:
            return None
        mid = int(match[1])
        centre = body.get('matchCentreData') or {}
        if not (who_valid(body, mid) and str(centre.get('matchId',mid)) == str(mid)
                and all((centre.get(s) or {}).get('teamId') for s in ('home','away'))):
            raise ValueError('Invalid event file')
        return {}
    match = re.fullmatch(r'(average_positions|shotmap|rating_breakdown|heatmap)/(\d+)(?:/(\d+))?', key)
    if not match:
        return None
    kind, mid, pid = match.groups()
    if bool(pid) != (kind in ('rating_breakdown','heatmap')):
        raise ValueError('Unexpected player scope')
    endpoint = 'event/'+mid+'/' + ('player/'+pid+'/' if pid else '') + kind.replace('_','-')
    validate_payload(endpoint, body)
    return dict(match_id=mid, player_id=pid, resource=kind,
                arrays=sorted(k for k,v in body.items() if isinstance(v,list)))


def publish(root, output, provider, selections):
    root, output = Path(root).resolve(), Path(output).absolute()
    if provider not in ('whoscored','sofascore'):
        raise ValueError('Unknown analysis export')
    if output.is_symlink() or root == output.resolve() or root in output.resolve().parents or output.resolve() in root.parents:
        raise ValueError('Keep analysis exports separate from the raw archive')
    events = provider == 'whoscored'
    name = 'raw-events-manifest.json' if events else 'spatial-manifest.json'
    fmt = EVENTS if events else MAPS
    output.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(output)+'.lock', timeout=0):
        manifest = output/name
        if manifest.is_symlink():
            raise ValueError('Invalid linked manifest')
        if manifest.is_file():
            prior = json.loads(manifest.read_text(encoding='utf-8'))
            if prior.get('format') != fmt or prior.get('provider') != provider:
                raise ValueError(f'Unrecognized export at {output}')
        elif output.exists() and any(output.iterdir()):
            raise ValueError(f'Missing {name} in existing export {output}')
        else:
            prior = {'files':[]}
        files = {f['path']:f for f in prior['files']}
        counts = Counter()
        changed = invalid = 0
        seen = set()
        # Qualifier migration leaves the original JSON in the parent archive.
        # Process the dedicated folder first and use the shared provider key
        # only once. Remove obsolete aliases from the manifest, never the disk.
        qualifier_parents = {'champions-league-qualifiers':'champions-league',
                             'europa-league-qualifiers':'europa-league'}
        sources = [root] + ([root/p for p in LEGACY_SUBTREES] if events else [])
        for competition, season in sorted(selections,key=lambda pair:(pair[0] not in qualifier_parents,pair)):
            if not re.fullmatch('[a-z0-9-]+',competition) or not re.fullmatch(r'\d{4}-\d{4}',season):
                raise ValueError('Invalid export scope')
            for base in sources:
                folder = base/competition/season/'raw'
                paths = sorted((folder/provider).glob('*.json'))
                if base != root:
                    paths += sorted(folder.glob('*.json'))
                for path in paths:
                    if root not in path.resolve().parents:
                        raise ValueError('Invalid raw response path')
                    raw = path.read_bytes()
                    try:
                        saved = json.loads(raw)
                        info = describe(saved, provider)
                    except (ValueError, TypeError, AttributeError):
                        invalid += 1
                        continue
                    if info is None:
                        continue
                    target = ResponseCache(output/competition/season/'raw').path(provider, saved['key'])
                    rel = target.relative_to(output).as_posix()
                    if competition in qualifier_parents:
                        parent_rel = (Path(qualifier_parents[competition])/Path(rel).relative_to(competition)).as_posix()
                        files.pop(parent_rel,None)
                    elif competition in qualifier_parents.values():
                        qualifier_rel = (Path(competition+'-qualifiers')/Path(rel).relative_to(competition)).as_posix()
                        if qualifier_rel in files and (output/qualifier_rel).is_file():
                            continue
                    if rel in seen:
                        continue
                    seen.add(rel)
                    if target.resolve() != output.resolve()/rel:
                        raise ValueError('Linked export destination')
                    digest = sha256(raw).hexdigest()
                    if not target.is_file() or sha256(target.read_bytes()).hexdigest() != digest:
                        if target.exists() and rel not in files:
                            raise ValueError(f'Unmanaged export file {rel}')
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with NamedTemporaryFile(dir=target.parent, delete=False) as handle:
                            handle.write(raw)
                        try:
                            atomic_replace(Path(handle.name), target)
                        finally:
                            Path(handle.name).unlink(missing_ok=True)
                        changed += 1
                    files[rel] = dict(path=rel,size=len(raw),sha256=digest,**info)
        for rel in files:
            counts[tuple(rel.split('/')[:2])] += 1
        result = dict(format=fmt, provider=provider, files=[files[k] for k in sorted(files)],
                      skipped_invalid_responses=invalid,
                      seasons=[{'competition':c,'season':s,('matches' if events else 'files'):n}
                               for (c,s),n in sorted(counts.items())])
        if files and result != prior:
            output.mkdir(parents=True,exist_ok=True)
            atomic_json(manifest,result,indent=2)
        return dict(changed=changed, invalid=invalid, total=len(files), selected=len(seen))
