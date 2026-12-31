"""Refresh active schedules, collect missing match resources and package local changes."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import sys

from filelock import FileLock, Timeout
import config
from concordance.layout import compiled_root
from fixtures import dataset as catalogue
from fixtures.fotmob_review import supplement, collect_rounds
from fixtures.incremental import export_uncontested, without_disputes
from fixtures.builder import COMPETITIONS as FIXTURES, current_season_start, _slug
from providers import ProviderError
from providers.transports.fotmob_update import UpdateFotMob, region
from providers.identityReview import identity_scope
from providers.transports.bridge import extension_scope, acquire_bridge
from storage.layout import system_path
from storage.pandasStore import PandasStore, atomic_json
from .cli import SPATIAL_CAPTURE_MODES, create_sofascore_client, create_fotmob_client, create_whoscored_client
from .jobCompletion import CompletionStore
from .maintenance import foreground
from .qualifiers import reuse_checkpoint
from .seasonRunner import SeasonRunner
from .selection import COMPETITIONS, competition_by_name, season_label, season_key, in_competition
from .updatePlan import MAP_NAMES, plan


def now():
    return datetime.now(timezone.utc).isoformat()


def options(argv):
    parser = argparse.ArgumentParser(prog='main.py --update', description=__doc__)
    settings = config.UPDATES
    parser.add_argument('--fotmob', choices=('online','local','rounds'), default='online',
                        help='Use the provider, local imports, or Chrome matchweek navigation')
    parser.add_argument('--fotmob-review-dir', type=Path,
                        help='Read partial extension fixture exports here instead of the season import folder')
    parser.add_argument('--fotmob-region', type=region, default=os.environ.get('FOTMOB_REGION','USA'))
    parser.add_argument('--refresh-cooldown', action='store_true',
                        help='Try one fresh FotMob league request during a local access pause')
    parser.add_argument('--reuse-schedules', action='store_true',
                        help='Resume using complete cached schedules. Missing feeds still refresh.')
    parser.add_argument('--season', default=settings['season'], help='auto, 2026/27 or 2026-2027')
    parser.add_argument('--competition',action='append',help='Detail competition. Repeat to select several.')
    parser.add_argument('--spatial','--sofascore-spatial-capture',choices=SPATIAL_CAPTURE_MODES,default=settings['spatial_capture'])
    parser.add_argument('--maps-only',action='store_true',help='Only backfill maps for saved matches, without schedule or statistical requests')
    parser.add_argument('--preview',action='store_true',help='Refresh schedule caches and show gaps without match requests or packaging')
    parser.add_argument('--no-package',action='store_false',dest='package',default=settings['package_after_update'])
    parser.add_argument('--data-root',type=Path,default=config.DATA_ROOT)
    parser.add_argument('--dataset-root',type=Path,default=config.DATASET_ROOT)
    parser.add_argument('--dashboard',action='store_true',help='Open the local update dashboard without starting a worker')
    schedule = parser.add_mutually_exclusive_group()
    schedule.add_argument('--install-schedule',action='store_const',dest='schedule',const='install')
    schedule.add_argument('--remove-schedule',action='store_const',dest='schedule',const='remove')
    schedule.add_argument('--scheduled',action='store_const',dest='schedule',const='run',help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.fotmob == 'rounds' and (args.maps_only or args.schedule or args.dashboard or args.reuse_schedules or args.fotmob_review_dir):
        parser.error('--fotmob rounds requires a manual fixture refresh with the default season import folder')
    if args.refresh_cooldown and (args.maps_only or args.fotmob!='online' or args.dashboard or args.schedule):
        parser.error('--refresh-cooldown requires a manual online update or preview')
    if args.maps_only and args.spatial=='fast':
        parser.error('Choose standard or all for --maps-only')
    current = current_season_start()
    args.season = season_label(current if args.season=='auto' else args.season)
    args.start = int(args.season[:4])
    if not 2010<=args.start<=current:
        parser.error('Choose a season from 2010 through the current season')
    names = args.competition or settings['competitions']
    args.details = list(COMPETITIONS) if names=='all' else list(dict.fromkeys(competition_by_name(n) for n in names))
    parents = {c.parent or c.name for c in args.details}
    args.fixtures = [c for c in FIXTURES if (not args.competition or c.name in parents)
                     and args.start in catalogue.fixture_seasons.years(c,args.start,args.start)]
    if args.fotmob_review_dir is not None:
        args.fotmob_review_dir = args.fotmob_review_dir.expanduser().resolve()
        if not args.fotmob_review_dir.is_dir():
            parser.error('--fotmob-review-dir must be an existing folder')
    args.data_root = args.data_root.expanduser().resolve()
    args.dataset_root = args.dataset_root.expanduser().resolve()
    if args.dataset_root.name in ('spatial_dataset','raw_events_dataset'):
        parser.error('The dataset root must be separate from the event and spatial exports')
    return args


def bridge_report(message, **kwargs):
    if os.environ.get('SCRAPER_DASHBOARD_RUN') == '1' and '127.0.0.1:' in message:
        print('Connection code hidden. Run a terminal preview to pair Chrome.', **kwargs)
    else:
        print(message, **kwargs)


def clients_for(stack, args):
    root = args.data_root
    stack.enter_context(extension_scope())
    bridge,_ = acquire_bridge(report=bridge_report, connect_timeout=config.TRANSPORT['extension']['manual_wait_seconds'],
        diagnostics_dir=system_path(root,'extension_diagnostics')/'collector',
        session_path=root/'_system/config/extension-session.json')
    bridge.start()
    clients = {name:stack.enter_context(factory(root,name)) for name,factory in (
        ('sofascore',create_sofascore_client),('whoscored',create_whoscored_client))}
    online = stack.enter_context(create_fotmob_client(root,'fotmob')) if args.fotmob=='online' and not args.maps_only else None
    clients['fotmob'] = UpdateFotMob(online, root/'_system/imports/fotmob'/args.season, args.fotmob_region,
                                     retry_pending=args.refresh_cooldown)
    if args.fotmob == 'rounds':
        from providers.transports.fotmob import ExtensionFotMobClient
        rounds = ExtensionFotMobClient(root, bridge=bridge)
        stack.callback(rounds.close)
        clients['fotmob'].round_browser = rounds
    return clients


def saved_events(directory):
    path = directory/'schedule.json'
    return json.loads(path.read_text(encoding='utf-8'))['events'] if path.exists() else []


def backfill(runner, events, pending, saved):
    """Request only the missing maps. Leave provider stats and event streams alone."""
    sofa = runner.clients['sofascore']
    for event in events:
        mid = event['id']
        if mid not in pending:
            continue
        store = PandasStore(runner.directory/'match_checkpoints'/str(mid))
        if not store.exists:
            continue
        data = store.from_csv()
        match = data.matches[mid]
        if hasattr(sofa,'register_event'):
            sofa.register_event(event)
        runner.reset_missing_maps(match,pending[mid])
        original = runner.spatial
        try:
            runner.spatial = tuple(k for k in original if MAP_NAMES[k] in pending[mid])
            errors = runner._collect_spatial(match,event,sofa)
        finally:
            runner.spatial = original
        store.to_csv(data)
        from .ensembleProgress import record_match
        record_match(match,collected_here=True)
        saved(mid,'partial' if errors else 'complete')
        if runner._sofascore_blocked or getattr(sofa,'requires_manual_attention',False) is True:
            raise ProviderError('Sofascore paused during map collection. Resume the same command.')


def run_season(args, comp, feeds, clients, report, decisions, save):
    root = args.data_root
    directory = root/_slug(comp.name)/args.season
    events = feeds['sofascore']
    kwargs = dict(maps_only=args.maps_only,retry=config.UPDATES['retry_incomplete'])
    def inspect():
        return plan(root,comp,args.season,events,args.spatial,decisions,**kwargs)
    row = inspect()
    if not args.maps_only:
        row['fotmob_pending'] = sum('new' in needs or 'fotmob_enrichment' in needs for needs in row['pending'].values())
    report['competitions'].append(row)
    if row['no_checkpoint']:
        print(f"{comp.name}: skipping {len(row['no_checkpoint'])} fixtures without local match checkpoints",flush=True)
    print(f"{comp.name}: {row['finished']} finished, {row['remaining']} outstanding, {len(row['legacy'])} legacy qualifiers",flush=True)
    save()
    if args.preview or not events:
        return
    if not args.maps_only:
        fresh = {e['id'] for e in events if e['status']['type']=='finished'}
        prior = {e['id'] for e in saved_events(directory) if in_competition(e,comp) and e['status']['type']=='finished'}
        if prior-fresh:
            raise ValueError(f'{comp.name} schedule lost {len(prior-fresh)} finished games. Retaining previous season.')
    conflicts = report.get('fixture_conflicts', [])
    held = {item['sofascore_match_id'] for group in conflicts for item in group['fixtures']}
    if conflicts:
        feeds = without_disputes(feeds, conflicts)
        # Preserve previously saved disputed fixtures without introducing new ones.
        feeds['sofascore'].extend(e for e in saved_events(directory) if str(e['id']) in held)
        if not feeds['sofascore']:
            row.update(unresolved=row['pending'], state='needs review')
            save()
            return
    for mid in row['legacy']:
        if str(mid) not in held:
            reuse_checkpoint(root,comp,args.season,mid)
    if not args.maps_only and not row['pending'] and not row['legacy'] and (directory/'config.json').exists() and (directory/'job.json').exists():
        previous = saved_events(directory)
        current = sorted([e for e in events if in_competition(e,comp) and e['status']['type']=='finished'],
                         key=lambda e:(e['startTimestamp'],e['id']))
        if previous==current:
            row.update(unresolved={},state='needs review' if row['remaining'] else 'up to date')
            save()
            return
    runner = SeasonRunner(clients,directory,spatial=SPATIAL_CAPTURE_MODES[args.spatial])
    def saved(mid, state):
        row['saved'].append(mid)
        row['last_status'] = state
        save()
    if args.maps_only:
        backfill(runner,events,row['pending'],saved)
    else:
        job_path = directory/'job.json'
        job = json.loads(job_path.read_text(encoding='utf-8')) if job_path.exists() else {}
        if job and (job.get('competition')!=comp.name or season_label(job['season'])!=args.season):
            raise ValueError(f'Wrong saved job for {comp.name} {args.season}')
        job.update(competition=comp.name,season=season_key(args.season),providers=list(runner.providers),
                   sofascore_spatial_capture=args.spatial,spatial=list(runner.spatial),workflow_version=3)
        directory.mkdir(parents=True,exist_ok=True)
        if not job_path.exists() or json.loads(job_path.read_text(encoding='utf-8'))!=job:
            atomic_json(job_path,job)
        targets = {mid:needs for mid,needs in row['pending'].items() if str(mid) not in held}
        if report.get('fotmob_pause') or not feeds.get('fotmob'):
            feeds = dict(feeds, fotmob=[])
            targets = {mid:needs for mid,needs in targets.items() if needs != ['fotmob_enrichment']}
        runner.run(comp.name,args.season,build_csvs=False,compile_events=False,
                   schedules=feeds,targets=targets,on_saved=saved)
        if runner.fotmob_pause:
            report['fotmob_pause'] = f'FotMob deferred (HTTP {runner.fotmob_pause})'
        if runner._sofascore_blocked or any(getattr(c,'requires_manual_attention',False) is True for c in clients.values()):
            raise ProviderError('Provider paused. Check the extension and resume the same command.')
    after = inspect()
    if not args.maps_only:
        row['fotmob_pending'] = sum('new' in needs or 'fotmob_enrichment' in needs for needs in after['pending'].values())
    row['remaining'] = after['remaining']
    row['unresolved'] = after['pending']
    row['state'] = 'needs review' if row['remaining'] else 'up to date'
    save()


def collect(args, clients, report, save):
    root = args.data_root
    decisions = CompletionStore(root).snapshot()
    schedules, coverage, blocked = {}, [], {}
    def progress(event, **info):
        if event == 'provider_started':
            report['provider'] = info['provider']
            print('  Checking', info['provider'], flush=True)
            save()
        elif event == 'provider_finished':
            print(' ', info['provider'], info['status'], info['current_fixtures'], 'fixtures', flush=True)
            report['provider'] = ''
            save()

    if not args.maps_only:
        for comp in args.fixtures:
            report.update(stage='Refreshing fixtures',current=comp.name)
            save()
            print('Refreshing',comp.name,args.season,flush=True)
            feeds, records = catalogue.schedules(root,clients,comp,args.start,refresh=not args.reuse_schedules,blocked=blocked,active_update=True,progress=progress)
            directory = getattr(args, 'fotmob_review_dir', None) or root/'_system/imports/fotmob'/args.season
            if args.fotmob == 'rounds' and comp.fotmob_id and comp.kind == 'league' and 'fotmob' not in blocked:
                entry = report.setdefault('fotmob_rounds', {}).setdefault(comp.name, {})
                def round_progress(number, total, count):
                    entry.update(rounds_read=number, total_rounds=total, fixtures=count)
                    print(f'  FotMob round {number}/{total} — {count} unique fixtures', flush=True)
                    save()
                try:
                    report['provider'] = 'fotmob'
                    print('  Opening FotMob matchweeks in Soccer Collector', flush=True)
                    save()
                    path = collect_rounds(clients['fotmob'].round_browser, directory, comp, args.season,
                                          atomic_json, round_progress)
                    entry['file'] = path.name
                except (ProviderError, ValueError) as exc:
                    from .reporting import redact
                    entry['error'] = redact(str(exc))[:240]
                    print('  FotMob rounds stopped:', entry['error'], flush=True)
                    report['schedule_gaps'].append(comp.name+' / FotMob rounds')
                    if getattr(exc, 'status_code', None) in (401, 403, 429):
                        blocked['fotmob'] = str(exc)
                finally:
                    report['provider'] = ''
                    save()
            reader = getattr(clients.get('fotmob'), 'review_event', None) if args.fotmob in ('local','rounds') else None
            review = supplement(directory, comp, args.season, feeds, records, reader)
            if review:
                report.setdefault('fotmob_reviews', {})[comp.name] = review
                print(f"  FotMob partial export: {review['visible']} IDs, {review['already_known']} known, "
                      f"{review['added']} verified additions, {len(review['pending_ids'])} pending, "
                      f"{review['rejected']} files rejected", flush=True)
            coverage.extend(records)
            report['schedule_gaps'].extend(f"{r['competition']} / {r['provider']}" for r in records
                                           if r['status'] not in ('complete','deferred'))
            for record in records:
                if record['provider'] == 'fotmob':
                    report.setdefault('fotmob_schedules', {})[comp.name] = {
                        'status': record['status'], 'fixtures': record['fixtures'], 'source': record['source']}
                    if args.fotmob == 'local' and record['status'] not in ('complete','deferred'):
                        print('  Check local FotMob response files for', comp.name, 'league ID', comp.fotmob_id, flush=True)
            if 'fotmob' in blocked and not report.get('fotmob_pause'):
                code = re.search(r'\b(401|403|429)\b', blocked['fotmob'])
                report['fotmob_pause'] = 'FotMob deferred' + (' (HTTP '+code[1]+')' if code else '')
                print(report['fotmob_pause'], 'Continuing with other providers.', flush=True)
                save()
            fatal = set(blocked) - {'fotmob'}
            if fatal or getattr(clients.get('fotmob'),'requires_manual_attention',False) is True:
                from .reporting import redact
                reasons = ', '.join(f'{name} ({redact(blocked[name])[:240]})' for name in sorted(fatal))
                raise ProviderError('Provider paused during fixture refresh: '+(reasons or 'shared Chrome connection unavailable'))
            if feeds and any(r['provider']=='sofascore' and r['status']=='complete' for r in records):
                schedules[comp.name] = feeds
        if not schedules:
            raise ValueError('No fresh baseline. Existing fixtures were retained.')
        if not args.preview:
            report.update(stage='Reconciling fixtures',current='')
            save()
            output = compiled_root(args.dataset_root)/'fixtures.csv'
            output.parent.mkdir(parents=True,exist_ok=True)
            snapshots = [(c,args.start,schedules[c.name]) for c in args.fixtures if c.name in schedules]
            scope = dict(current_season=current_season_start(),requirements_as_of=now(),
                         refreshed_season=args.season,competitions=list(schedules),incremental=True)
            def record_conflicts(groups):
                report.setdefault('fixture_conflicts', []).extend(groups)
                for group in groups:
                    ids = ', '.join(item['sofascore_match_id'] for item in group['fixtures'])
                    note = f"Review {group['provider']} {group['match_id']} / Sofascore {ids}"
                    report['schedule_gaps'].append(note)
                    print(note, flush=True)
                save()

            def publish(batch):
                return catalogue.export(batch,coverage,root,output,scope=scope,incremental=True,
                                        targets={(c.name,args.season) for c in args.details})

            with FileLock(str(output)+'.lock',timeout=0):
                result = export_uncontested(snapshots, publish, record_conflicts)
                report['changed_fixture_ids'] = result['changed_fixture_ids']
    for comp in args.details:
        report.update(stage='Checking matches' if args.preview else 'Collecting',current=comp.name)
        if args.maps_only:
            events = saved_events(root/_slug(comp.name)/args.season)
            if not events and comp.parent:
                events = [e for e in saved_events(root/_slug(comp.parent)/args.season) if in_competition(e,comp)]
            feeds = {'sofascore':events}
        else:
            feeds = schedules.get(comp.parent or comp.name)
        if not feeds or not feeds['sofascore']:
            report['schedule_gaps'].append(comp.name+' / no schedule')
            continue
        with foreground(root,_slug(comp.name)+'/'+args.season):
            run_season(args,comp,feeds,clients,report,decisions,save)


def package(args,report,save):
    from .datasetPackaging import package_saved
    from .updateExports import publish
    report.update(stage='Packaging',current='')
    save()
    if not args.maps_only and package_saved(args.data_root,args.dataset_root,mode='incremental'):
        raise ValueError('Dataset package incomplete. Saved checkpoints are available for retry.')
    scope = {(_slug(c.name),args.season) for c in args.details}
    for provider,folder in [('whoscored','raw_events_dataset'),('sofascore','spatial_dataset')]:
        if args.maps_only and provider=='whoscored':
            continue
        if provider=='sofascore' and args.spatial=='fast':
            continue
        report[provider] = publish(args.data_root,args.dataset_root.with_name(folder),provider,scope)
        print(folder,report[provider],flush=True)
    diagnostic = args.dataset_root/'coverage.json'
    if not args.maps_only and diagnostic.exists():
        review=json.loads(diagnostic.read_text(encoding='utf-8'))
        problems=(review.get('package_diagnostic') or {}).get('failed',[])
        report['package_failures']=[row['season_path'] for row in problems]


def execute(args, clients=None):
    root = args.data_root
    output = args.dataset_root
    if root==output or root in output.parents or output in root.parents:
        raise ValueError('Choose separate data and dataset roots')
    marker = root/'.soccer-scraper.json'
    if not marker.exists():
        if root.exists() and any(root.iterdir()):
            raise ValueError('Use the existing marked scraper data directory or an empty directory')
        root.mkdir(parents=True,exist_ok=True)
        atomic_json(marker,{'format':1})
    if json.loads(marker.read_text(encoding='utf-8')).get('format')!=1:
        raise ValueError('Unknown scraper data root')
    folder = root/'_system/updates'
    folder.mkdir(parents=True,exist_ok=True)
    with FileLock(str(folder/'update.lock'),timeout=0):
        report = dict(started_at=now(), pack_requested=args.package and not args.preview,season=args.season,spatial=args.spatial,preview=args.preview,
                      fotmob_mode=args.fotmob,maps_only=args.maps_only,reuse_schedules=args.reuse_schedules,stage='Starting',current='',competitions=[],schedule_gaps=[])
        def save():
            atomic_json(folder/'latest.json',report)
        save()
        try:
            with ExitStack() as stack:
                if not args.preview:
                    from .ensemble import ensemble_session
                    stack.enter_context(ensemble_session(root,root.parent/'ensemble_data',background=True))
                stack.enter_context(FileLock(str(system_path(root,'.collector.lock')),timeout=0))
                stack.enter_context(identity_scope(root))
                if clients is None:
                    clients = {} if args.maps_only and args.preview else clients_for(stack,args)
                collect(args,clients,report,save)
                if args.package and not args.preview:
                    package(args,report,save)
            gaps = bool(report.get('fotmob_pause') or report.get('package_failures') or report['schedule_gaps'] or any(r['remaining'] for r in report['competitions'])
                        or any(report.get(p,{}).get('invalid') for p in ('sofascore','whoscored')))
            report.update(stage='Preview' if args.preview else 'Needs review' if gaps else 'Maps checked' if args.maps_only else 'Up to date',current='')
            if not args.preview and not gaps:
                atomic_json(folder/'last-success.json',dict(report,finished_at=now()))
            return 2 if report.get('fotmob_pause') or report['schedule_gaps'] or (gaps and not args.preview) else 0
        except BaseException as exc:
            from .reporting import redact
            report.update(stage='Paused',error=redact(str(exc))[:500])
            raise
        finally:
            report['finished_at']=now()
            save()
            atomic_json(folder/(report['started_at'].replace(':','-')+'.json'),report)
            print(report['stage'],report.get('error',''),folder/'latest.json',flush=True)


def main(argv=None):
    try:
        args=options(argv)
        settings=config.UPDATES['automatic']
        if args.schedule in ('install','remove'):
            from .updateSchedule import configure
            return configure(args.schedule,settings)
        if args.schedule=='run' and not settings['enabled']:
            print('Automatic updates disabled.')
            return 0
        if args.dashboard:
            if args.preview or args.maps_only or args.competition or not args.package and config.UPDATES['package_after_update']:
                raise ValueError('Choose preview, map mode or competition in the dashboard itself')
            from dashboard.updates import serve
            return serve(args)
        return execute(args)
    except (Timeout,ProviderError,ValueError,OSError,KeyError) as exc:
        print(f'Update paused: {exc}',file=sys.stderr)
        return 2
