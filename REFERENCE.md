# Reference

Every command and its options, the config files, the public API, the tests and the project layout. Start with the [README](README.md) to set the project up. The reasons behind it are in the [design notes](DESIGN.md).

## Usage

### Resolve accounts to PUUIDs

```bash
python manage.py resolve
```

Resolves every account in the config and caches the result. Exits 0 when every account succeeded and 1 if any failed, so a scheduled run can be checked by its exit status.

### Fetch and store matches

```bash
python manage.py ingest
```

Stops at the first page whose matches are all already stored and that reaches back to where the account's last finished run got to (`accounts.synced_through`), which makes a routine run take about five seconds rather than ten minutes. The first run for an account, or after the column was added, sweeps its whole window once. PS first ingestion may take 4-10 minutes depending on how many accounts you're trying to ingest.

```bash
python manage.py ingest --full
```

Sweeps each account's entire window instead, which is how the stop rule gets checked for gaps.

```bash
python manage.py ingest --match 65edead3-8ddb-4dfe-a028-08578a52ae97
python manage.py ingest --match "https://tracker.gg/valorant/match/65edead3-8ddb-4dfe-a028-08578a52ae97"
```

Fetches only the matches named, by id or by a link containing one, and stores them like any other, archive included. The API's list for an account can leave out games it still serves by id: a full sweep of one account returned all 249 matches its list held, while Tracker.gg showed 11 more in one act. Repeat `--match` for several; each id is reported as stored, already stored, or not served.

### The dashboard

```bash
python manage.py runserver
```

Then sign in at http://127.0.0.1:8000/. The dashboard is private: every page needs a login, and a new page is private unless its view says otherwise.

Its URLs follow the Worker's, so `/stats/combined/agent` is the same split in HTML here and in JSON there, and `/stats/donner%20kebab%23bossm` is one account. Filters go in the query string and every link keeps them:

| | |
|---|---|
| `?season=e11a5` | one act; `all` for every act; left out, the latest act, as on the Worker |
| `?start=2026-09-01&end=2026-10-01` | a UTC range, the start included and the end not |
| `?account=name%23tag` | repeat it to combine any subset; left out, every account |
| `?recent=50` | on the match list, how many to show: 20, 50, 100 or `all` |

The tabs cover every split the Worker serves, plus two things that stay private: the match-by-match list with a headshot sparkline, and the status page, with each account's sync point and the last ten ingest runs, including any that did not finish. Changing a filter or a tab swaps the panel in place with htmx and updates the address bar; with JavaScript off every link and the filter form still work as plain pages.

Every figure comes from the same `db` queries and `stats` functions `report` uses, so the page and the terminal cannot disagree. The trend charts on Months and Acts are drawn from values the server rendered into the page, rounded as the table under them is, and only for a measure with at least three periods that are not all equal.

htmx and Chart.js are committed in `static/vendor/` at pinned versions, with their sources and checksums in its README, so the dashboard makes no request to a third party.

### Print the stats

```bash
python manage.py report
```

```bash
python manage.py report --split agent
python manage.py report --split role
python manage.py report --split map
python manage.py report --split month
python manage.py report --split act
python manage.py report --split agent-map
python manage.py report --split side
python manage.py report --split weapon
python manage.py report --account "donner kebab#bossm"
python manage.py report --account "donner kebab#bossm" --account "the alchemist#fmab"
python manage.py report --queue competitive
python manage.py report --season e11a5
python manage.py report --season latest
python manage.py report --start 2026-09-01 --end 2026-10-01
python manage.py report --recent 20
```

Reads the local database only and makes no API calls. Without `--season` every act is combined. `--start` and `--end` narrow any view to a UTC date or time range, start included and end not, so `--end 2026-10-01` keeps all of 30 September; they combine with `--season`. `--split month` and `--split act` run oldest first, as trends. `--split agent-map` lists each agent's maps under it and stars its best: the highest win rate among maps with at least 5 matches. `--recent N` lists the latest N matches one by one, newest first, then a line of headshot % across them. Repeating `--account` combines exactly those accounts, still counting a match they played together once; without it, every account is combined. The headline view also prints each account's current rank, peak rank and level, for the act chosen.

### Rebuild from the archive

`rebuild` works only on an SQLite file for now, and refuses on PostgreSQL. A PostgreSQL version is the next piece of work. To run it on a file, name the file for that one command:

```bash
DATABASE_URL=sqlite:///$PWD/valstats.db python manage.py rebuild
DATABASE_URL=sqlite:///$PWD/valstats.db python manage.py rebuild --replace
```

Every match's raw API response is stored compressed in `match_archives`. When the extractor learns to read a new field, `rebuild` replays every archived match through it, so the new column is filled for all of history and not just for matches ingested from then on. It makes no API calls, which matters because the API no longer serves the older matches.

It copies the database to `valstats.rebuilt.db`, migrates the copy, empties the match tables and replays the archive into them. The copy keeps Django's own tables, so the login and the migration history survive. It then compares every column the old file already had against the rebuilt one, and `--replace` swaps the new file in only if they all match, keeping the old one as `valstats.before-rebuild-<timestamp>.db`.

A schema change is a new migration in `matches/migrations`. When it adds a column the archive can fill, run `rebuild` instead of `migrate`: the migration then runs on the copy, the column is filled from the archive, and the old file, which lacks the column, is the one compared against.

### Load an SQLite file into PostgreSQL

```bash
python manage.py load_sqlite valstats.db
```

Fills an empty PostgreSQL database by replaying the file's archived responses, the way `rebuild` does. It opens the file read-only and loads everything in one transaction, so a run that fails leaves nothing behind. Logins and the ingest history do not come across; make the login again with `createsuperuser`.

### Publish the aggregates

```bash
python manage.py ingest --publish
```

Every ingest run ends by writing the export to `worker/stats.sql`, which is local and takes under a second. `--publish` also loads it into D1 with wrangler, but not after a run in which any account failed, since quietly short figures on the public API are worse than slightly stale ones. By hand, the same two steps are:

```bash
python manage.py export
cd worker && npx wrangler d1 execute valstats --remote --file stats.sql -y
```

The export runs from the repo root, the load from `worker/`. Each export begins with `worker/schema.sql`, which drops and makes every published table again, so nothing from an earlier export survives and a schema change reaches D1 with no separate migration. Check it landed:

```bash
curl -s https://valstats-api.ixng.workers.dev/stats/combined | grep -E 'season|matches'
```

## Settings

Settings come from `.env`, and `.env.example` lists them all.

**`DATABASE_URL`** names the database. `postgres:///valstats` has no host, so it connects to the server on this machine as your own user. The database is created with `--locale=C`, which sorts text by its bytes, so `Ronin3265` comes before `donner kebab`. Homebrew's default sorts like a dictionary and puts them the other way round. A database's locale cannot be changed after it is created.

**`DEBUG` and `SECRET_KEY`.** Without `DEBUG=true`, Django refuses to start unless `SECRET_KEY` is set, so a server that forgot its settings fails closed.

Migrations own the schema. Every command except `rebuild` refuses to run against a database with unapplied migrations, and says to migrate first, rather than failing on a missing table.

## Config files

**The map lookup table.** `maps.toml` holds the competitive maps that get prefilled, so a map with no matches yet appears in a breakdown instead of being left out. Ingestion still inserts any other map it meets, so no match ends up pointing at a missing row.

A malformed config raises `ConfigError` with the file, the entry number and the field at fault, and nothing catches it: as a bad config should stop a run with a sentence rather than a traceback.

`maps.toml` holds the competitive maps that get prefilled into the map lookup table, so the dashboard can show a map with no matches yet instead of leaving it out.

`weapons.toml` names the three weapon ids the API sends without a name: Chamber's Headhunter and Tour de Force, and Neon's Overdrive, each identified from who used it across the archive.

`agents.toml` gives every agent its role (Controller, Duelist, Initiator or Sentinel), which match data never includes. If you play an agent it does not list yet, `manage.py ingest` names them at the end of every run until it is added.

## Deployed API

The aggregates are published as a read-only JSON API on Cloudflare Workers, backed by D1:

**https://valstats-api.ixng.workers.dev**

| Route | Returns |
|---|---|
| `/` | the acts and accounts held, with ready-made URLs for each view |
| `/stats/{account}` | that account's overall totals and rates, and its rank, peak rank and level |
| `/stats/{account}/agent` | one entry per agent |
| `/stats/{account}/role` | one entry per role |
| `/stats/{account}/map` | one entry per map |
| `/stats/{account}/month` | one entry per UTC calendar month, oldest first |
| `/stats/{account}/act` | one entry per act, oldest first |
| `/stats/{account}/agent-map` | each agent with its maps, and its best map: the highest win rate among maps played at least 5 times |
| `/stats/{account}/side` | attack and defence, per round |
| `/stats/{account}/weapon` | kills with each weapon, and how the rounds carrying it went |

Every match view includes KAST%, aces and flawless rounds alongside K/D, ACS, ADR, damage delta and headshot %.

**Not published, on purpose:** the match-by-match list (`manage.py report --recent`) and arbitrary date ranges (`--start`, `--end`). Both need one row per match, and only sums leave the machine. Acts and months are the finest grain the API serves.

`{account}` is `combined` or a percent-encoded Riot ID, so `donner%20kebab%23bossm`.

**The latest act by default.** Every stats route shows the most recently played act unless asked otherwise: `?season=e11a5` for one act, `?season=all` for every act combined. A figure averaged over two years of play at three different ranks describes no period of time, so the whole history has to be asked for by name. Every response states the act it covers.

**Rank is per account only.** It is published in its own table rather than beside the sums, because a rank is neither a sum nor an average, and `combined` has no rank since there is nothing to pool.

**Ingestion stays local.** The Worker holds no API key and calls no third-party service. `export_d1.py` reads the database through the same functions `report.py` uses and writes the derived totals as SQL, which wrangler pushes to D1. No per-match rows and no raw responses are published, so the nine other players in each match never leave the machine.

**Rates are computed in the Worker, not stored**, for the same reason the local database stores raw sums: a stored percentage cannot be re-aggregated. The cost is that the derivation exists twice, in `stats.py` and in `worker/src/index.ts`, and the two have to be changed together.

## Deploy your own

Set the project up first by following the [README](README.md#set-it-up) with your own Riot IDs and API key.

Then sign up at [dash.cloudflare.com/sign-up](https://dash.cloudflare.com/sign-up) and enable a workers.dev subdomain under Workers & Pages. The free plan is enough.

Every wrangler command runs from `worker/`, where `wrangler.jsonc` lives.

```bash
cd worker
npx wrangler login
npx wrangler d1 create <db-name>
```

`d1 create` prints a `database_id`. In `worker/wrangler.jsonc`, replace `database_id` with yours, set `database_name` to `<db-name>`, and change `name` since it becomes your hostname.

```bash
cd .. && python manage.py export
cd worker && npx wrangler d1 execute <db-name> --remote --file stats.sql -y
npx wrangler deploy
```

`deploy` prints your URL, in the form `https://<name>.<your-subdomain>.workers.dev`. Opening it returns your index JSON.

There are no secrets to set in Cloudflare. The Worker holds no API key and calls nothing but its own database.

`stats.sql` carries the schema, so there is no separate schema step. To publish new numbers later, run `python manage.py ingest --publish`, after changing `--publish`'s database name in `ingest.py` to yours. `deploy` is only for Worker code changes.

## Tests and CI

255 tests, run by GitHub Actions on every push and every pull request along with
`ruff` and `black --check`.

```bash
pip install -r requirements-dev.txt
pytest -v
```

| File | Tests | What it covers |
|---|---|---|
| `tests/test_config.py` | 16 | Every way a config file can be malformed, a misspelt role, and that the real weapons and agents files load |
| `tests/test_db.py` | 64 | The per-match counting rule, choosing any subset of accounts, enemy-only damage, attack and defence, kills with a weapon against rounds carrying it, roles and which agents lack one, the queue and act filters, date ranges at their edges and every query honouring them, the month and act trends, agents by map, the match-by-match series, rank and peak rank, idempotency, the split allowlist, foreign key enforcement |
| `tests/test_ingest.py` | 41 | First bloods, and the round analysis: KAST and the trade window, enemy-only kills and damage, aces, flawless rounds, surrendered rounds, which side attacked, and how a weapon is named; where paging stops, including past a page of games shared with another account, that a run that gives up or hits the page cap records nothing, fetching single matches by id or Tracker.gg link, that every run exports while only `--publish` loads it, and never after a failed account, and that each run is recorded for the status page, including one stopped by a rejected key |
| `tests/test_stats.py` | 16 | The formulas, per match, per side and per weapon, against figures worked out by hand, that no rounding happens, the zero-denominator cases, and how an agent's best map is chosen |
| `tests/test_rebuild.py` | 15 | That the archive reproduces the database, fills a new column, gives agents their roles, carries each account's sync point, and that a changed value is caught; that rebuilding a whole file keeps Django's tables, replays into emptied tables and never writes to the old file; that `load_sqlite` fills PostgreSQL from a file, leaves nothing behind if it fails partway, and refuses a missing file, a database that already has matches, or one that is not PostgreSQL |
| `tests/test_export.py` | 11 | What gets published per act, that only the splits the Worker serves are published and in the order the local queries give, agent-map rows, KAST, aces and flawless rounds, attack and defence, weapons, that ranks are never combined, and that the export loads into the Worker's schema |
| `tests/test_migrations.py` | 3 | That the migrations create every match table, that the four two-column foreign keys survive, and that no model change lacks a migration |
| `tests/test_commands.py` | 6 | That every script has a `manage.py` command, that one runs and a failed run exits non-zero, and that the commands refuse a database with unapplied migrations, except `rebuild` |
| `tests/test_web.py` | 41 | That settings refuse to start without a `SECRET_KEY` outside development and read `DEBUG` strictly, that every page sends a signed-out visitor to login and opens for a signed-in one, signing in and out, and that the admin turns away anyone not staff |
| `tests/test_dashboard.py` | 27 | The figures on each rendered page, read out of the HTML and checked against ones worked out by hand: the overview and the counting rule, ticking accounts, one account's own page, rank and level, the latest act by default, date ranges, bad filters explained, every split, the best map, which trends get a chart and that its values are the table's, the match list and how many it shows, htmx getting only the swapped block and the shortest URL, and the status page |
| `tests/test_isolation.py` | 1 | That a database test run on its own, in a fresh pytest, never opens the configured database |
| `tests/test_report.py` | 14 | Rounding at display, including that a delta rounding to zero prints without a minus sign, choosing accounts with `--account`, date ranges and bad ones, the starred best map, and the recent matches with their sparkline |

The tests need a running PostgreSQL, with `DATABASE_URL` set, and no API key. Django creates a separate `test_valstats` on the same server and deletes it afterwards. GitHub Actions starts its own PostgreSQL 18 for each run. The config tests read fixtures committed to the repository. Every database test runs against a database built from the migrations once per run, inside a transaction rolled back when the test ends, so no test can contaminate another. The rebuild tests use migrated files in a temporary folder, reached as second databases the way `rebuild` reaches its own.

## Project layout

**The pipeline**, in the order the data moves through it:

| | |
|---|---|
| `config.py` | loads the config files and the API key |
| `api.py` | HTTP client: rate limiting, retries, typed errors |
| `resolve.py` | resolves accounts to PUUIDs |
| `ingest.py` | fetches matches and stores them |
| `rebuild.py` | rebuilds an SQLite database from its archive of raw responses |
| `db.py` | the connection, writes and aggregation queries |
| `stats.py` | turns the stored sums into rates |
| `report.py` | prints the stats in a terminal |
| `export_d1.py` | writes the aggregates out as SQL for the deployed API |

**The Django site:**

| | |
|---|---|
| `manage.py` | Django's entry point |
| `valstats/` | settings, read from the environment, and the URLs |
| `users/` | the custom `User` model |
| `matches/` | the match tables, created by hand-written SQL in its migration 0001, and the `manage.py` commands that run the pipeline |
| `dashboard/` | the private dashboard: `filters.py` reads the query string, `panels.py` builds each split from `db` and `stats`, `views.py` serves the pages |
| `templates/` | the base page and the login page |
| `static/` | the CSS design system, the chart script, and the vendored htmx and Chart.js |

**Everything else:**

| | |
|---|---|
| `accounts.toml`, `maps.toml`, `weapons.toml`, `agents.toml` | the accounts to track, the map lookup table, names for nameless weapon ids, and every agent's role |
| `worker/` | the Cloudflare Worker and its D1 schema |
| `tests/` | pytest suite, with one-defect config fixtures |
| `.github/workflows/` | the CI workflow |
| `pyproject.toml`, `requirements*.txt` | pytest configuration and pinned dependencies |
| `DESIGN.md`, `REFERENCE.md` | the design notes, and this file |

If you are reading the code, start with `ingest.py` for how matches are fetched and stored, then `db.py` for the aggregation queries and the counting rule they implement.
