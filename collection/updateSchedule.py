"""Opt-in Windows Task Scheduler integration. Run as the signed-in user."""
import subprocess
import sys
from pathlib import Path
import config

TASK = 'SoccerAnalysisScraper-CurrentSeason'


def command(action, settings):
    if action == 'remove':
        return ['schtasks.exe','/Delete','/TN',TASK,'/F']
    if not settings['enabled']:
        raise ValueError('Enable updates.automatic.enabled before installing the daily task')
    run = subprocess.list2cmdline([str(Path(sys.executable).absolute()),str(config.PROJECT_ROOT/'main.py'),
                                  '--update','--scheduled'])
    return ['schtasks.exe','/Create','/SC','DAILY','/ST',settings['time'],'/IT','/TN',TASK,'/TR',run,'/F']


def configure(action, settings):
    if sys.platform != 'win32':
        raise ValueError('Install or remove the scheduled task on Windows (MSI)')
    return subprocess.run(command(action,settings),check=False).returncode
