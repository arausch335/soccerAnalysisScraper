"""Local dashboard controls for the same one-shot update as the CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import webbrowser

import config
from collection.selection import COMPETITIONS
from collection.workerIdentity import read_worker_id


def render_index(assets: Path) -> bytes:
    """Mount the season controls alongside the existing dataset tab."""
    page = (assets / "index.html").read_text(encoding="utf-8")
    panel = (assets / "updates.html").read_text(encoding="utf-8")
    for anchor, fragment in (
        ('</head>', '<script defer src="/updates.js"></script>'),
        ('<button data-tab="dataset">', '<button data-tab="updates">Season updates</button>'),
        ('<section id="dataset"', panel),
    ):
        page = page.replace(anchor, fragment + anchor, 1)
    return page.replace(
        'Dataset production runs only with <code>main.py --package</code>.',
        'Package saved data explicitly or with a current-season update.',
    ).encode("utf-8")


class Controls:
    def __init__(self, model):
        self.model = model
        self.lock = threading.Lock()
        self.child = None

    @property
    def directory(self):
        return self.model.root/'_system/updates'

    def status(self):
        def read(name):
            file = self.directory/name
            return json.loads(file.read_text(encoding='utf-8')) if file.is_file() else {}
        last = read('latest.json')
        with self.lock:
            code = self.child.poll() if self.child else None
            running = self.child is not None and code is None
        return dict(running=running, exit_code=code, machine=read_worker_id(self.model.root),
                    competitions=[c.name for c in COMPETITIONS], default=config.UPDATES['spatial_capture'],
                    last_success=read('last-success.json').get('finished_at'), latest=last)

    def start(self, value):
        if not isinstance(value,dict) or set(value)-{'fotmob'}!={'action','competition','spatial'}:
            raise ValueError('Invalid update request')
        mode, comp, action = value['spatial'],value['competition'],value['action']
        if mode not in ('fast','standard','all') or comp not in ['',*(c.name for c in COMPETITIONS)]:
            raise ValueError('Choose a supported competition and map setting')
        if action not in ('preview','collect','maps') or (action=='maps' and mode=='fast'):
            raise ValueError('Choose Standard or All for a map backfill')
        cmd=[sys.executable,'-u',str(config.PROJECT_ROOT/'main.py'),'--update',
             '--data-root',str(self.model.root),'--dataset-root',str(self.model.dataset_root),'--spatial',mode]
        source = value.get('fotmob', 'online')
        if source not in ('local', 'online'):
            raise ValueError('Unknown FotMob source')
        if source == 'local':
            cmd.extend(['--fotmob','local'])
        if comp:
            cmd.extend(['--competition',comp])
        if action!='collect':
            cmd.append('--preview' if action=='preview' else '--maps-only')
        with self.lock:
            if self.child is not None and self.child.poll() is None:
                raise ValueError('An update is already active')
            self.directory.mkdir(parents=True,exist_ok=True)
            with (self.directory/'dashboard.log').open('a',encoding='utf-8') as log:
                self.child=subprocess.Popen(cmd,cwd=config.PROJECT_ROOT,stdout=log,stderr=subprocess.STDOUT,
                                              env=dict(os.environ, SCRAPER_DASHBOARD_RUN='1'))


def serve(args):
    from .server import start_server
    from config.workerPlan import load_plan
    plan=load_plan()
    server=start_server(args.data_root,args.data_root.parent/'ensemble_data',plan.path,
                        read_worker_id(args.data_root),plan.dashboard['port'],dataset_root=args.dataset_root)
    try:
        print('Local update dashboard',server.url+'#updates',flush=True)
        webbrowser.open(server.url+'#updates')
        server.thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
    return 0
