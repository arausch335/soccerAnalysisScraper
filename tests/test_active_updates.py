import csv
import json
from unittest.mock import Mock, patch

import pytest
from collection import update
from collection.updateExports import publish
from collection.updateSchedule import command
from collection.cli import SPATIAL_CAPTURE_MODES
from config.workerPlan import requested_resources
from fixtures import dataset as catalogue
from fixtures.incremental import merge_rows
from providers.cache import ResponseCache
from tests.test_providers import Sofa, event, Fot
from tests.test_fixture_dataset import Sofa as ScheduleSofa, Fot as ScheduleFot, Who as ScheduleWho
from storage.pandasStore import PandasStore



def opts(tmp, *flags):
    return update.options(['--data-root',str(tmp/'data'),'--dataset-root',str(tmp/'dataset'),
                           '--season','2024/25','--competition','EPL',*flags])


def test_modes():
    args = update.options([])
    assert len(args.details)==9 and len(args.fixtures)>9
    assert args.spatial=='standard' and args.package
    assert SPATIAL_CAPTURE_MODES['standard']==('average_positions','shotmap')
    assert set(requested_resources(['combined'],'standard'))-set(requested_resources(['combined'],'fast'))=={'average_positions','shotmaps'}
    assert update.options(['--competition','Champions League Qualifiers']).fixtures[0].name=='Champions League'
    assert update.options(['--season','2024/25','--no-package']).package is False


def test_schedule_disabled():
    with patch.object(update,'execute') as run:
        assert update.main(['--scheduled'])==0
        run.assert_not_called()
    with pytest.raises(ValueError):
        command('install',dict(enabled=False))
    cmd=command('install',dict(enabled=True,time='04:20'))
    assert cmd[cmd.index('/ST')+1]=='04:20' and '--update --scheduled' in cmd[cmd.index('/TR')+1]


def test_preserve_history_and_ids(tmp_path):
    output=tmp_path/'fixtures.csv'
    output.write_text('sofascore_match_id,season,whoscored_match_id,whoscored_fixture_check,status\n1,2022-2023,41,validated,finished\n2,2024-2025,42,validated,notstarted\n')
    fresh=dict(sofascore_match_id='2',season='2024-2025',status='finished',whoscored_match_id='')
    rows,changed=merge_rows(output,[fresh])
    assert len(rows)==2 and changed==['2'] and fresh['whoscored_match_id']=='42'
    with pytest.raises(ValueError):
        merge_rows(output,[dict(fresh,season='2023-2024')])


def test_preview_does_not_collect(tmp_path):
    args=opts(tmp_path,'--preview')
    args.start=2010
    args.season='2010-2011'
    clients=dict(sofascore=ScheduleSofa(),fotmob=ScheduleFot(),whoscored=ScheduleWho())
    with patch.object(update,'package') as package:
        assert update.execute(args,clients)==0
        package.assert_not_called()
    report=json.loads((tmp_path/'data/_system/updates/latest.json').read_text())
    assert report['competitions'][0]['pending']=={'100':['new']}
    assert not (tmp_path/'data/premier-league').exists()
    assert not (tmp_path/'dataset').exists()


def test_repeated_refresh_then_backfill(tmp_path):
    args=opts(tmp_path,'--no-package')
    sofa=Sofa()
    clients=dict(sofascore=sofa,fotmob=Fot(),whoscored=Mock())
    events=[event(1),dict(event(2),status={'type':'notstarted'})]
    feeds=dict(sofascore=events,fotmob=[],whoscored=[])
    def refresh(root,clients,comp,start,**kw):
        return feeds,[dict(provider=p,competition=comp.name,season=args.season,source='provider_schedule',
                           error='',status='complete',fixtures=len(v)) for p,v in feeds.items()]
    directory=tmp_path/'data/premier-league/2024-2025'
    def finish(mid):
        store=PandasStore(directory/'match_checkpoints'/str(mid))
        data=store.from_csv()
        meta=data.matches[mid].metadata
        meta['provider_status'].update(fotmob='complete',whoscored='complete')
        for name in ('fotmob','whoscored'):
            cache=ResponseCache(directory/'raw')
            cache.fetch(name,f'match/{mid}',lambda:{'match_id':mid})
            meta.setdefault('raw_response_files',{})[name]=str(cache.path(name,f'match/{mid}').relative_to(directory))
        store.to_csv(data)
    with patch.object(catalogue,'schedules',refresh):
        assert update.execute(args,clients)==2
        assert sofa.calls==[1]
        finish(1)
        assert update.execute(args,clients)==0
        assert sofa.calls==[1]
        events[1]=event(2)
        assert update.execute(args,clients)==2
        assert sofa.calls==[1,2]
        finish(2)
        assert update.execute(args,clients)==0
    matches=tmp_path/'dataset/concordance/metadata/compiled/fixtures.csv'
    with matches.open() as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==2 and all(r['status']=='finished' for r in rows)
    with patch.object(sofa,'player_heatmap',wraps=sofa.player_heatmap) as heat,patch.object(sofa,'shotmap') as shots:
        full=opts(tmp_path,'--maps-only','--spatial','all','--no-package')
        assert update.execute(full,clients)==0
        assert heat.call_count==4
        assert update.execute(full,clients)==0
        assert heat.call_count==4
        shots.assert_not_called()
        assert sofa.calls==[1,2]


def test_export_keeps_other_seasons(tmp_path):
    root=tmp_path/'data'
    dest=tmp_path/'events'
    def add(year,mid):
        ResponseCache(root/'premier-league'/year/'raw').fetch('whoscored',f'match/{mid}',lambda:{
            'match_id':mid,'matchCentreData':{'statusCode':6,'events':[{'id':1}],
            'home':{'teamId':1},'away':{'teamId':2}}})
        return publish(root,dest,'whoscored',{('premier-league',year)})
    assert add('2024-2025',1)['total']==1
    assert add('2025-2026',2)['total']==2
    assert add('2025-2026',2)['changed']==0
    ResponseCache(root/'premier-league/2025-2026/raw').fetch('sofascore','rating_breakdown/1/7',lambda:{'defensive':[],'ball-carries':[]})
    assert publish(root,tmp_path/'maps','sofascore',{('premier-league','2025-2026')})['total']==1


def test_active_season_cannot_freeze_new_matches(tmp_path):
    from collection.jobCompletion import assess, configuration, CompletionStore
    from config.workerPlan import Job
    job=Job('active','active','msi','Premier League','2026/2027',('combined',),'standard')
    state={'completed':{configuration(job):{'done':True,'configuration':configuration(job)}}}
    schedule=dict(competition=job.competition,season='2026-2027',match_ids=[1,2],kind='combined')
    with patch('fixtures.builder.current_season_start',return_value=2026):
        result=assess(job,{},[schedule],{},state)
        assert set(result['remaining'])=={'1','2'}
        assert not CompletionStore(tmp_path).freeze(job,state['completed'][configuration(job)],0)
    with patch('fixtures.builder.current_season_start',return_value=2027):
        assert assess(job,{},[schedule],{},state)['frozen']


def test_dashboard_mounts_season_controls():
    from pathlib import Path
    from dashboard import updates

    page = updates.render_index(Path(updates.__file__).parent).decode()
    for tag in ('data-tab="updates"', 'id="updates"', 'src="/updates.js"', 'id="update-run"'):
        assert page.count(tag) == 1
    assert page.index('/dashboard.js') < page.index('/updates.js')
    assert page.index('id="updates"') < page.index('id="dataset"')
    assert 'Dataset production runs only' not in page


def test_dashboard_scopes(tmp_path):
    from dashboard.updates import Controls
    from types import SimpleNamespace
    control=Controls(SimpleNamespace(root=tmp_path/'data',dataset_root=tmp_path/'dataset'))
    with patch('dashboard.updates.subprocess.Popen') as popen:
        with pytest.raises(ValueError):
            control.start(dict(action='collect',competition='--package',spatial='fast'))
        popen.assert_not_called()
        control.start(dict(action='maps',competition='Premier League',spatial='all'))
        assert popen.call_args.args[0][-3:]==['--competition','Premier League','--maps-only']
        popen.return_value.poll.return_value=None
        with pytest.raises(ValueError):
            control.start(dict(action='preview',competition='',spatial='standard'))


def test_partial_package_and_repeat(tmp_path):
    args=opts(tmp_path)
    clients=dict(sofascore=Sofa(),fotmob=Fot(),whoscored=Mock())
    feeds=dict(sofascore=[event(1)],fotmob=[],whoscored=[])
    records=[dict(provider=p,competition='Premier League',season=args.season,source='provider_schedule',
                  error='',status='complete' if v else 'partial',fixtures=len(v)) for p,v in feeds.items()]
    with patch.object(catalogue,'schedules',return_value=(feeds,records)):
        assert update.execute(args,clients)==2
        assert (tmp_path/'dataset/raw_data/premier-league/2024-2025/fixtures.csv').exists()
        assert (tmp_path/'spatial_dataset/spatial-manifest.json').exists()
        assert update.execute(args,clients)==2
        assert clients['sofascore'].calls==[1]


@pytest.mark.parametrize('provider',['whoscored','sofascore'])
def test_archive_keeps_legacy_copy_but_manifest_counts_qualifier_once(tmp_path,provider):
    root=tmp_path/'data'
    dest=tmp_path/'export'
    season='2026-2027'
    parent='champions-league'
    qualification=parent+'-qualifiers'
    payload={'match_id':9,'matchCentreData':{'statusCode':6,'events':[{'id':1}],
             'home':{'teamId':1},'away':{'teamId':2}}} if provider=='whoscored' else {'shotmap':[]}
    key='match/9' if provider=='whoscored' else 'shotmap/9'
    for name in (parent,qualification):
        ResponseCache(root/name/season/'raw').fetch(provider,key,lambda:payload)
    assert publish(root,dest,provider,{(parent,season)})['total']==1
    result=publish(root,dest,provider,{(parent,season),(qualification,season)})
    assert result['total']==result['selected']==1
    assert json.loads(next(dest.glob('*manifest.json')).read_text())['seasons'][0]['competition']==qualification
    assert ResponseCache(root/parent/season/'raw').path(provider,key).is_file()


def test_fixture_pause_preserves_status_and_redacts_url(tmp_path):
    args = opts(tmp_path, '--preview')

    def denied(*args, blocked, **kwargs):
        blocked['sofascore'] = 'Sofascore HTTP 403 https://example.com/private'
        return {}, []

    with patch.object(catalogue, 'schedules', denied):
        with pytest.raises(update.ProviderError, match='Sofascore HTTP 403') as error:
            update.collect(args, {}, {'schedule_gaps': []}, lambda: None)
    assert 'private' not in str(error.value)


def test_fotmob_denial_keeps_preview_and_other_feeds(tmp_path):
    from providers.httpClient import ProviderRequestError
    args = opts(tmp_path, '--preview')
    args.start, args.season = 2010, '2010-2011'
    fot = ScheduleFot()
    fot.seasons = Mock(side_effect=ProviderRequestError('HTTP 401', status_code=401))
    clients = dict(sofascore=ScheduleSofa(), fotmob=fot, whoscored=ScheduleWho())
    assert update.execute(args, clients) == 2
    report = json.loads((args.data_root/'_system/updates/latest.json').read_text())
    assert report['stage'] == 'Preview'
    assert report['schedule_gaps'] == ['Premier League / fotmob']
    assert report['fotmob_pause'] == 'FotMob deferred (HTTP 401)'
    assert report['competitions'][0]['finished'] == 1


def test_midseason_denial_and_later_backfill(tmp_path):
    from fixtures.builder import _fotmob_event
    args = opts(tmp_path, '--no-package')
    fot = Fot()
    fot.blocked = True
    sofa = Sofa()
    clients = dict(sofascore=sofa, fotmob=fot, whoscored=Mock())
    feeds = dict(sofascore=[event(1),event(2)],whoscored=[],
                 fotmob=[_fotmob_event(r,47,2024,False) for r in fot.season_events()])
    records = [dict(provider=p,competition='Premier League',season=args.season,source='provider_schedule',
                    error='',status='complete' if v else 'partial',fixtures=len(v)) for p,v in feeds.items()]
    with patch.object(catalogue,'schedules',return_value=(feeds,records)):
        assert update.execute(args,clients)==2
        assert fot.calls == [101] and sofa.calls == [1,2]
        report = json.loads((args.data_root/'_system/updates/latest.json').read_text())
        assert report['fotmob_pause'] == 'FotMob deferred (HTTP 403)'
        assert report['competitions'][0]['fotmob_pending'] == 2
        fot.blocked = False
        assert update.execute(args,clients)==2
        assert fot.calls == [101,101,102] and sofa.calls == [1,2]
        report = json.loads((args.data_root/'_system/updates/latest.json').read_text())
        assert report['competitions'][0]['fotmob_pending'] == 0


def test_local_fotmob_validates_identity_and_metadata(tmp_path):
    from tests.test_providers import fot_payload
    client = update.UpdateFotMob(None,tmp_path,'USA')
    body = dict(details=dict(id=47),allAvailableSeasons=['2024/2025'],
                overview=dict(selectedSeason='2024/2025'),fixtures=dict(allMatches=Fot().season_events()))
    (tmp_path/'league-47.json').write_text(json.dumps(body))
    assert client.seasons(47) == ['2024/2025']
    assert len(client.season_events(47,'2024/2025')) == 3
    with pytest.raises(update.ProviderError):
        client.season_events(47,'2025/2026')
    path = tmp_path/'match-101.json'
    path.write_text(json.dumps(fot_payload()))
    assert client.match_details(101)['general']['matchId']=='101'
    for bad in (fot_payload(102), dict(fot_payload(),headers={'cookie':'example'}), {'log':{}}):
        path.write_text(json.dumps(bad))
        with pytest.raises(update.ProviderError) as err:
            client.match_details(101)
        assert 'example' not in str(err.value)
    assert client.network_requests == 0


def test_online_fotmob_reuses_current_and_checks_other_season(tmp_path):
    client = Mock()
    body = dict(allAvailableSeasons=['2024/2025','2023/2024'],overview=dict(selectedSeason='2024/2025'),
                fixtures=dict(allMatches=Fot().season_events()))
    client.get.return_value = body
    fot = update.UpdateFotMob(client,tmp_path,'usa_ca')
    fot.seasons(47)
    assert len(fot.season_events(47,'2024/2025'))==3
    client.get.assert_called_once_with('leagues',dict(id=47,ccode3='USA_CA'))
    with pytest.raises(update.ProviderError):
        fot.season_events(47,'2023/2024')
    assert client.get.call_args.args[1]['season']=='2023/2024'


@pytest.mark.parametrize('code',[401,403,429])
def test_denial_never_switches_transports(tmp_path,code):
    from providers.httpClient import ProviderRequestError
    api, extension = Mock(), Mock()
    api.get.side_effect = ProviderRequestError('denied',status_code=code)
    client = update.create_fotmob_client(tmp_path,http=api,extension=extension)
    fot = update.UpdateFotMob(client,tmp_path,'USA')
    for cid in [47,48]:
        with pytest.raises(ProviderRequestError):
            fot.seasons(cid)
    assert api.get.call_count == 1
    extension.get.assert_not_called()


def test_local_schedule_preview_and_regression(tmp_path):
    args = opts(tmp_path,'--preview','--fotmob','local')
    args.start, args.season = 2010, '2010-2011'
    directory = tmp_path/'imports'
    directory.mkdir()
    body = dict(details=dict(id=47), allAvailableSeasons=['2010/2011'],
                overview=dict(selectedSeason='2010/2011'),
                fixtures=dict(allMatches=ScheduleFot().season_events(47,'2010/2011')))
    path = directory/'league-47.json'
    path.write_text(json.dumps(body))
    clients = dict(sofascore=ScheduleSofa(), fotmob=update.UpdateFotMob(None,directory,'USA'),
                   whoscored=ScheduleWho())
    assert update.execute(args,clients)==0
    checkpoint = catalogue._checkpoint(args.data_root,'fotmob',args.fixtures[0],2010)
    original = checkpoint.read_bytes()
    body['fixtures']['allMatches'][0]['id'] = 1234
    path.write_text(json.dumps(body))
    assert update.execute(args,clients)==2
    assert checkpoint.read_bytes()==original


def test_dashboard_local_mode_and_private_log(tmp_path,monkeypatch,capsys):
    from dashboard.updates import Controls
    from types import SimpleNamespace
    control=Controls(SimpleNamespace(root=tmp_path/'data',dataset_root=tmp_path/'dataset'))
    with patch('dashboard.updates.subprocess.Popen') as popen:
        control.start(dict(action='preview',competition='',spatial='fast',fotmob='local'))
        assert popen.call_args.args[0][-3:]==['--fotmob','local','--preview']
        monkeypatch.setenv('SCRAPER_DASHBOARD_RUN',popen.call_args.kwargs['env']['SCRAPER_DASHBOARD_RUN'])
        update.bridge_report('http://127.0.0.1:1234/#private')
        assert 'private' not in capsys.readouterr().out
