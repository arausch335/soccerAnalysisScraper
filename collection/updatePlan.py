"""Determine missing active-season work from saved match checkpoints."""
import csv
import pandas as pd
import json
from collections import defaultdict
from types import SimpleNamespace

from config.workerPlan import Job
from fixtures.builder import _slug
from storage.pandasStore import PandasStore
from .cli import SPATIAL_CAPTURE_MODES
from .completion import sofascore_stats_complete
from .jobCompletion import scoped_decisions
from .seasonRunner import _is_awarded
from .selection import in_competition, season_key

MAP_NAMES = {'average_positions':'average_positions', 'shotmap':'shotmaps',
             'heatmap':'heatmaps', 'rating_breakdown':'action_maps'}


def waivers(root, comp, season, mode, decisions):
    job = Job('update','update','local',comp.name,season_key(season),('combined',),mode)
    result = defaultdict(set)
    instructions = root/'_system/workers/main-instructions.json'
    if instructions.is_file():
        for command in json.loads(instructions.read_text(encoding='utf-8')).get('jobs',{}).values():
            if command.get('competition') == comp.name and command.get('season') == season:
                for mid, names in command.get('waivers',{}).items():
                    result[int(mid)].update(names)
    for entry in scoped_decisions(job, decisions).values():
        if entry['match_id']:
            names = result[int(entry['match_id'])]
            if entry['action']=='unavailable':
                names.add(entry['resource'])
            else:
                names.discard(entry['resource'])
    return result


def snapshot(directory, mid):
    store = PandasStore(directory/'match_checkpoints'/str(mid))
    if not store.exists:
        return None
    folder = store.current_directory
    # Read the same immutable checkpoint generation as the runner, without building
    # all player, trait and team objects for every already completed fixture.
    rows = pd.read_csv(folder/'matches.csv',dtype=str,keep_default_na=False)
    if len(rows)!=1 or rows.iloc[0]['id']!=str(mid):
        raise ValueError(f'Wrong match in checkpoint {mid}')
    metadata = json.loads(rows.iloc[0]['metadata'])
    with (folder/'performances.csv').open(encoding='utf-8',newline='') as handle:
        players = [row['player_id'] for row in csv.DictReader(handle)
                   if float(row['minutes_played'] or 0)>0 or any(
                       src.get('appeared') for src in json.loads(row['raw_stats']).get('_providers',{}).values())]
    return metadata, players


def missing(directory, mid, mode, waived, maps_only=False):
    state = snapshot(directory,mid)
    if state is None:
        return ['new'] if not maps_only else []
    metadata, players = state
    needs = []
    if not maps_only:
        if not sofascore_stats_complete(SimpleNamespace(metadata=metadata), require_momentum=mode=='all'):
            needs.append('sofascore_stats')
        for provider, name in [('fotmob','fotmob_enrichment'),('whoscored','whoscored_stats')]:
            if metadata.get('provider_status',{}).get(provider)!='complete':
                needs.append(name)
            else:
                relative = metadata.get('raw_response_files',{}).get(provider)
                if not relative or not (directory/relative).is_file():
                    needs.append('whoscored_events' if provider=='whoscored' else name)
    states = metadata.get('sofascore_spatial_status',{})
    files = metadata.get('sofascore_spatial_files',{})
    for kind in SPATIAL_CAPTURE_MODES[mode]:
        keys = players if kind in ('heatmap','rating_breakdown') else [None]
        for key in keys:
            status = (states if key is None else states.get(key,{})).get(kind)
            path = (files if key is None else files.get(key,{})).get(kind)
            if status != 'complete' or not path or not (directory/path).is_file():
                needs.append(MAP_NAMES[kind])
                break
    return sorted(set(needs)-set(waived))


def plan(root, comp, season, events, mode, decisions, *, maps_only=False, retry=True):
    directory = root/_slug(comp.name)/season
    exceptions = waivers(root,comp,season,mode,decisions)
    relevant = [e for e in events if in_competition(e,comp)]
    finished = [e for e in relevant if e['status']['type']=='finished']
    pending, skipped, legacy, reviewed, absent = {}, [], [], [], []
    for event in finished:
        mid = event['id']
        if _is_awarded(event):
            reviewed.append(mid)
            continue
        source = directory
        if comp.parent and not (directory/'match_checkpoints'/str(mid)/'CURRENT.json').is_file():
            parent = root/_slug(comp.parent)/season
            if (parent/'match_checkpoints'/str(mid)/'CURRENT.json').is_file():
                legacy.append(mid)
                source = parent
        if maps_only and not (source/'match_checkpoints'/str(mid)/'CURRENT.json').is_file():
            absent.append(mid)
            continue
        needs = missing(source,mid,mode,exceptions[mid],maps_only)
        if needs and (retry or 'new' in needs or maps_only):
            pending[mid] = needs
        elif needs:
            skipped.append(mid)
        elif exceptions[mid]:
            reviewed.append(mid)
    return dict(competition=comp.name, scheduled=len(relevant), finished=len(finished),
                pending=pending, skipped=skipped, legacy=legacy, reviewed=reviewed, no_checkpoint=absent,
                remaining=len(pending)+len(skipped), saved=[])
