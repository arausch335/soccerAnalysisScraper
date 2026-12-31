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

## FotMob sources and recovery

Online updates use the current league response for both season discovery and fixtures when the selected season matches and fixtures are present. Otherwise the collector requests the selected season separately. The default country code is USA. Use `--fotmob-region` or set the local `FOTMOB_REGION` environment variable before launching the dashboard to choose a provider-supported country or regional code. The region controls localization only.

If FotMob returns 401, 403 or 429, updates stop further FotMob requests for that run and respect the existing cooldown. Other providers continue while the shared Chrome connection and Sofascore baseline are available. The dashboard shows unresolved FotMob matches. Exit code 2 and **Needs review** indicate incomplete coverage. Run the same update again when data is available to fill the gaps. A preview checks schedules only.

### Import saved responses

Choose **Local JSON only** under FotMob on the MSI dashboard or pass `--fotmob local`. This switches only FotMob to local files. Other providers still use the network. Use only JSON response bodies you are authorized to use. Do not put browser exports, request headers, session credentials or HAR files in the import directory.

Place files under `data/_system/imports/fotmob/2026-2027/` for this season. Use native FotMob IDs.

- `league-47.json` is the Premier League response with details.id, allAvailableSeasons, overview.selectedSeason and fixtures.allMatches. Provide a separate file per league ID, including supplemental feeds when applicable.
- `match-123.json` is an example filename for match ID 123. Supply the finished match response with general, header and content including lineups. An existing valid cached match takes precedence.

Run from the scraper root on MSI.

```powershell
python main.py --update --competition "Premier League" --fotmob local --preview
python main.py --update --competition "Premier League" --fotmob local
```

Missing files remain gaps. An earlier saved schedule can still supply fixture IDs. A response for the wrong season or league cannot replace that schedule. Local mode expects one selected edition per league file. Competitions requiring multiple editions may still need online discovery. Use a terminal preview to pair the extension before running from the dashboard. Dashboard-launched updates suppress the connection code in their log.

## Resume after a fixture conflict

For an immediate retry after schedule discovery, run `python main.py --update --reuse-schedules`. This accepts complete saved schedules, including older ones. Missing or incomplete feeds can still make network requests. Omit the flag on subsequent regular updates to discover newly finished games.

When two Sofascore fixtures claim the same WhoScored or FotMob match, the incremental update preserves previously published links and excludes the disputed fixtures and provider match from this pass. Other fixtures continue. The dashboard shows the IDs under gaps. The `fixture_conflicts` list in `data/_system/updates/latest.json` records each candidate's competition, season, teams, kickoff, status and provider check. A run with conflicts remains incomplete and returns code 2. Review the candidate rows before changing any saved links. A regular refresh checks the conflict again. If every refreshed fixture is disputed, the update stops without publishing an empty batch.

### FotMob request order

Each online lookup checks the API transport first. Valid cached data can satisfy a lookup without network traffic. An eligible API failure can use the connected extension for that lookup only. Authentication denials, rate limits and active cooldowns stop fallback. The local JSON mode stays offline for FotMob.

Soccer Collector 0.8.4 and the Python client set Accept and Priority. Refresh requests include Cache-Control and Pragma for revalidation. The existing session or browser supplies language and browser-specific headers. Do not copy cookies, signed headers or browser captures into configuration.

## Manual FotMob cooldown check

Run `python main.py --update --refresh-cooldown --reuse-schedules` for one fresh FotMob league API check during a local 401/403 pause. Add `--preview --competition "Premier League"` to check a single schedule without collecting match details. Normal updates never request this exception. Cached schedules for other feeds remain eligible for reuse.

The check keeps normal request spacing, 429 limits and recorded server retry deadlines. Older versions stored only a combined deadline. For legacy 401/403 records with up to 24 hours remaining the command treats that deadline as local. A valid season directory clears the old pause if unchanged. A new denial renews the pause. No request is made if rate-limited or a recorded server deadline is still active. Run manually after stopping any active collector.


### FotMob page review (Soccer Collector 0.9.0)

For permitted manual review, open www.fotmob.com in a separate tab and expand **FotMob page review** in the popup. No Python connection is needed. For automatic collection, select a league and click **Auto collect**. Keep the popup open while the extension follows the Fixtures link and saves the rendered group. Select a game in the refreshed dropdown and click **Auto collect** again to save one combined match file. The extension checks the initial page and clicks available Stats, Lineup and Player stats controls. Close the popup to stop. Each capture waits three seconds before checking page readiness. A partial file can still have zero stat rows, especially before kickoff. The extension retains the numeric ID from the selected fixture when the match page drops its fragment. It checks the route and rejects conflicting IDs. A standalone match with no ID must be selected from Fixtures again.

For manual navigation, choose a league or All leagues and press **Click selected**. After navigation, reopen the popup or press **Scan page**. Choose Fixtures, check the season on the site, and scan again. Expand countries and change seasons directly on FotMob.

**Save visible JSON** downloads the rendered fixture links for the current view. Select a match and click through to review it. Scan and save each desired match tab separately. A match export contains visible team and player links and recognized left/right statistic rows. Unidentified schedule rows and timestamps without a timezone keep null values. Labels and links may include related teams or players, so verify them before use.

### Partial FotMob exports in the normal update

The updater looks for fotmob-review-fixtures-47.json and numbered Chrome copies in data/_system/imports/fotmob/2026-2027 by default, using the configured competition ID and season. To read exports directly from Downloads, run this PowerShell preview.

```powershell
python main.py --update --season 2026-2027 --competition "Premier League" --fotmob-review-dir "$HOME\Downloads" --preview
```

The fotmob_reviews section of latest.json counts known IDs and lists pending IDs. The updater deduplicates overlapping files and rejects wrong-season files and invalid or repeated IDs within a file. Visible labels alone cannot establish a kickoff, team identity or result. A partial export never replaces a schedule or clears a cooldown.

With --fotmob local, a missing or partial domestic league feed can also use finished native match-<id>.json bodies in the normal season import folder. Each addition needs the correct league, a decoded match and a unique finished Sofascore fixture with matching kickoff, score and ordered team names. The normal reconciliation checks still apply. The schedule stays partial. Visible match review files cannot supply native lineups or player statistics. Remove --preview to run collection.


### Collect numbered matchweeks with Chrome

For authorized collection, prepare and reload Soccer Collector 0.9.0, then connect the selected Chrome tab with the usual Python connection code. No popup review actions or transfers from Downloads are needed.

```powershell
python main.py --update --season 2026-2027 --competition "Premier League" --fotmob rounds --preview
```

This manual mode uses the extension for visible domestic league rounds and local files for native FotMob data. The default online mode is unchanged. An active FotMob cooldown still stops navigation. Keep the selected tab open with FotMob in English. Use a desktop-width window. The worker follows the league and Fixtures links, selects the season, clicks By round, reads the numbered options, selects Round 1 and advances through the remaining rounds. It stops on missing controls, unexpected round changes or duplicate match IDs. Cups and tournaments without numbered league rounds are outside this mode.

The preview writes a checkpoint after each round under data/_system/imports/fotmob/2026-2027. A successful traversal writes fotmob-review-fixtures-47-rounds.json. If stopped, the -rounds-partial.json checkpoint remains available for review. The next run starts at Round 1. The fotmob_rounds entry in latest.json shows progress. Partial exports retain visible labels and IDs, which cannot establish full native match data. The native schedule can still show missing or partial and the command can return 2 after collecting every round. Remove --preview to include the regular match update.
