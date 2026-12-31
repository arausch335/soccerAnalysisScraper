# Current-season updates

Run this from the scraper checkout on MSI with the soccerAnalysisScraper environment. Keep your existing data, Chrome extension and provider configuration. Main's monitor can stay open. Stop any collector on the same computer before starting this command. The local update uses the existing exclusive collector lock and the same extension session. A pruned Mac copy cannot stand in for MSI's raw archive.

## First run and weekly use

```sh
python main.py --update --preview
python main.py --update
```

The first command refreshes schedule caches and writes a gap report. It does not request player or match details, change the published dataset or start workers. Run the second command for the initial catch-up and every later refresh. In PyCharm select main.py and save `--update` as the script parameters. The no-argument worker launch is unchanged.

The season switches on July 1 UTC. By default, all active fixture competitions are checked. Detailed collection covers the five top divisions, Champions League, Europa League and both sets of qualifiers. Qualifiers share the parent schedule but have their own data folders. Add a repeated `--competition` flag to limit both the schedule refresh and detailed work. Historical worker assignments stay unchanged.

```sh
python main.py --update --season 2026/27 --competition "Premier League"
python main.py --update --competition "Champions League" --competition "Champions League Qualifiers"
python main.py --update --spatial fast --no-package
python main.py --update --maps-only --spatial all --competition "Premier League"
python main.py --update --dashboard
```

The dashboard opens on **Season updates**. Commands run on the machine hosting that dashboard. The controls show the current competition, saved games, outstanding games and last successful update. The calendar, active competition defaults and packaging preferences come from `updates` in config/settings.yaml.

## Map options

| Mode | Requests |
| --- | --- |
| fast | Existing combined match statistics and WhoScored events |
| standard | Fast plus Sofascore average positions and shot maps |
| all | Standard plus momentum, player heatmaps and player action maps where available |

The default for updates is standard. Historical workers keep their own settings. All can add two requests per participating player. The player action response can contain passes, dribbles, defensive actions and carries. Missing provider data remains visible as a gap. The scraper never manufactures absent coordinates.

Use `--maps-only --spatial all` for a separate map pass on existing checkpoints. This skips online schedule discovery, lineups, statistics, momentum and event requests. It exports the spatial files without rebuilding the statistics package. Run a normal update to add games played since your last schedule refresh. A maps-only run skips games with no local checkpoint and reports those IDs under no_checkpoint.

## Repeat runs and recovery

The update compares each finished fixture with local checkpoint generations and provider resources, including older missed games. Upcoming, postponed and cancelled fixtures stay in the calendar. Awarded results stay schedule-only. Existing reviewed exceptions are respected when available locally. The regular worker infrastructure can continue handling historical jobs. Active-season completion is recalculated instead of being frozen.

Provider schedule errors and missing resources produce a review status. A blocked provider pauses collection. If Chrome requests attention, complete the provider's normal check and rerun the same command. The update never clears the historical cache. An incomplete baseline cannot replace a finished season. A conflicting provider ID stops the affected merge for review.

A normal update invokes the existing incremental dataset package, including its MSI publication behavior. Use `--no-package` to collect without publishing. Incremental event and map exports are local siblings of dataset on the archive computer.

| Location | Contents |
| --- | --- |
| dataset/raw_data and dataset/concordance | Existing season tables, fixtures and IDs |
| raw_events_dataset/raw-events-manifest.json | WhoScored JSON inventory with relative paths and checksums |
| spatial_dataset/spatial-manifest.json | Sofascore JSON paths, match and player IDs, array names and checksums |
| data/_system/updates/latest.json | Latest run, initial gaps by match ID, saved IDs, remaining work, schedule changes and errors |
| data/_system/updates/last-success.json | Last successful non-preview run |
| data/_system/updates/dashboard.log | Output of dashboard-launched runs |

Updates retain other seasons. An existing raw export must have its original manifest. To update just the event export from saved files, run `python main.py --package-raw-events --incremental`. The analysis project still controls model runs and its own competition and season selections.

## Optional daily task on Windows

The task is disabled and unregistered by default. To opt in, set updates.automatic.enabled to true in config/settings.yaml, choose a quoted time such as "03:00" in local time, then run the following command once from the scraper environment on MSI.

```sh
python main.py --update --install-schedule
```

This registers or replaces only SoccerAnalysisScraper-CurrentSeason for the signed-in user, using the current interpreter and absolute script path. MSI must be awake and signed in. Chrome may need attention. Run the install command again after changing the time, interpreter or checkout. Setting enabled to false makes scheduled launches exit without collecting. To remove the task, run `python main.py --update --remove-schedule`. Manual updates work whether scheduling is enabled or disabled.
