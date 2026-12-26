# Valorant Stats Aggregator

[![CI](https://github.com/ixng/valorant-stats-aggregator/actions/workflows/ci.yml/badge.svg)](https://github.com/ixng/valorant-stats-aggregator/actions/workflows/ci.yml)

One combined stat table across several Valorant accounts, plus per-account breakdowns, with splits by agent and by map.

I made this because Tracker.gg shows each account separately, so there is inconvenience in having multiple tabs open when I am trying to check multiple accounts all at once (definitely NOT because I have multiple smurf accounts). This pulls the match data for every account I own into a local SQLite database and aggregates across all of them. I plan to eventually make Multi-user accounts with Django, which include logins, linking accounts, background syncing through one shared rate limiter. To turn this into an actual small scale product.

Right now the aggregates are published as a read-only JSON API on Cloudflare Workers, backed by D1, as proof the aggregation and the API requesting works. Heres the link: **https://valstats-api.ixng.workers.dev** (also talked about below where it is explained in more detail).

---

## Contents

- [Status](#status)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [Tests and CI](#tests-and-ci)
- [Design Decisions](#design-decisions)
- [Deployed API](#deployed-api)
- [Deploy your own](#deploy-your-own)
- [Verification](#verification)
- [Data constraints](#data-constraints)
- [Project layout](#project-layout)
---

## Status

Work in progress! Initially I structured my project in milestones as shown below. However, whilst working on the project I have made many changes as continuously adding CI tests to make sure there are no errors on merges, and even plan to use Django's ORM for records whilst continuing to use raw SQL for aggregation, and even add per-user account tracking, Postgres for storage and a real server I can use this application on.

OLD IDEA (with which what is done and what is not/ in progress)
| ACT | State |
|---|---|
| 1. API key and one successful request | done |
| 2. Config and identity resolution | done |
| 3. API client with rate limiting and retries | done |
| 4. Schema design | done |
| 5. Ingestion | done |
| 6. Aggregation | done |
| 7. Flask dashboard | aborted |
| 8. Scheduled runs | aborted |

With user accounts now in the scope, the web layer is written once in Django instead allowing: authentication, migrations and an admin interface are configuration rather than code.

NEW ADDITIONS! Which progress from Milestone 6 onwards
| SEASON | State |
|---|---|
| 1. Capture the data already archived but not stored | done |
| 2. Django, including the web interface | in progress |
| 3. User accounts and queued ingestion | not started |
| 4. Deployment and scheduled runs | not started |

## Requirements

- Python 3.12 or later, for `tomllib`
- An API key from the [HenrikDev unofficial VALORANT API](https://docs.henrikdev.xyz/valorant/general)

Two runtime dependencies, `requests` and `python-dotenv` . Everything else is standard library: `sqlite3`, `tomllib`, `zlib`.

Django for the web layer, with `dj-database-url` reading the database from `DATABASE_URL`.

Match data comes from the [HenrikDev unofficial VALORANT API](https://docs.henrikdev.xyz/valorant/general), because Riot's official VALORANT API does not issue personal keys and a multi-account tracker is not an approved production use case.


---

## Installation

```bash
git clone https://github.com/ixng/valorant-stats-aggregator.git
cd valorant-stats-aggregator
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## Configuration

**The API key.** Create a `.env` file in the project root:

```
HENRIK_KEY=your-key-here
```

`.env` is gitignored, and make sure the key is never written to source, logs or error messages.

**The accounts to track.** List them in `accounts.toml`:

My account for example:

```toml
[[accounts]]
name = "donner kebab"
tag = "bossm"
```

**The map lookup table.** `maps.toml` holds the competitive maps that get prefilled, so a map with no matches yet appears in a breakdown instead of being left out. Ingestion still inserts any other map it meets, so no match ends up pointing at a missing row.

A malformed config raises `ConfigError` with the file, the entry number and the field at fault, and nothing catches it: as a bad config should stop a run with a sentence rather than a traceback.

---

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file in the project root with a key from the HenrikDev Discord (https://api.henrikdev.xyz/dashboard/):

```
HENRIK_KEY=your-key-here
```

`.env` is gitignored and the key is never written to source, logs or error messages.

List the accounts to track in `accounts.toml`:

```toml
[[accounts]]
name = "donner kebab"
tag = "bossm"
```

`maps.toml` holds the competitive maps that get prefilled into the map lookup table, so the dashboard can show a map with no matches yet instead of leaving it out.

`weapons.toml` names the three weapon ids the API sends without a name: Chamber's Headhunter and Tour de Force, and Neon's Overdrive, each identified from who used it across the archive.

`agents.toml` gives every agent its role (Controller, Duelist, Initiator or Sentinel), which match data never includes. If you play an agent it does not list yet, `manage.py ingest` names them at the end of every run until it is added.

### The Django site

The dashboard is private, behind Django's login. Its settings come from the environment, through the same `.env` (`.env.example` lists them all). On a development machine, add:

```
DEBUG=true
```

Without `DEBUG=true`, Django refuses to start unless `SECRET_KEY` is set, so a server that forgot its settings fails closed.

Migrations own the schema. A database that already has the match tables is marked as migrated for them, after taking a copy, and then migrated for real for Django's own tables:

```bash
cp valstats.db valstats.before-django.db
python manage.py migrate matches 0001 --fake
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

A fresh database skips the `--fake` line. Then sign in at http://127.0.0.1:8000/.

Every command below refuses to run against a database with unapplied migrations, and says to migrate first, rather than failing on a missing table.

---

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

```bash
python manage.py rebuild
python manage.py rebuild --replace
```

Every match's raw API response is stored compressed in `match_archives`. When the extractor learns to read a new field, `rebuild` replays every archived match through it, so the new column is filled for all of history and not just for matches ingested from then on. It makes no API calls, which matters because the API no longer serves the older matches.

It copies the database to `valstats.rebuilt.db`, migrates the copy, empties the match tables and replays the archive into them. The copy keeps Django's own tables, so the login and the migration history survive. It then compares every column the old file already had against the rebuilt one, and `--replace` swaps the new file in only if they all match, keeping the old one as `valstats.before-rebuild-<timestamp>.db`.

A schema change is a new migration in `matches/migrations`. When it adds a column the archive can fill, run `rebuild` instead of `migrate`: the migration then runs on the copy, the column is filled from the archive, and the old file, which lacks the column, is the one compared against.

### Load an SQLite file into PostgreSQL

```bash
python manage.py load_sqlite valstats.db
```

Fills an empty PostgreSQL database by replaying the file's archived responses, the way `rebuild` does. It opens the file read-only and loads everything in one transaction, so a run that fails leaves nothing behind. Logins and the ingest history do not come across; make the login again with `createsuperuser`.

`rebuild` itself still works only on SQLite files, and refuses on PostgreSQL.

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
---

## Tests and CI

255 tests, run by GitHub Actions on every push and every pull request along with
`ruff` and `black --check`.

```bash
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
| `tests/test_isolation.py` | 1 | That a database test run on its own, in a fresh pytest, never opens the configured database file |
| `tests/test_report.py` | 14 | Rounding at display, including that a delta rounding to zero prints without a minus sign, choosing accounts with `--account`, date ranges and bad ones, the starred best map, and the recent matches with their sparkline |

The tests need a running PostgreSQL and no API key. The config tests read fixtures committed to the repository. Every database test runs against a database built from the migrations once per run, inside a transaction rolled back when the test ends, so no test can contaminate another. The rebuild tests use migrated files in a temporary folder, reached as second databases the way `rebuild` reaches its own.

---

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

---
## Deploy your own

Build your own `valstats.db` first by following [Installation](#installation), [Configuration](#configuration) and [Setup](#setup) with your own Riot IDs and API key.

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

--

## Design decisions

The key decisions I had to make during this project listed as bullet points:

**Accounts are keyed on PUUID, not `name#tag` -** Riot IDs are changable, so keying the history of a players matches on a display name means the day a rename happens new matches are only stored under the new name, and the old matches sit under the old name. Aggregation queries then become inaccurate. The puuid never changes so a rename only updates the name and tag of the accounts row.

**Resolution happens once per account and is cached -** A cached PUUID means that a rename doesn't break ingestion, since the matches endpoint is keyed on PUUID and the name is never needed again.

**All ten players in a match are stored, not just mine -** Player stats such as who is the MVP and leaderboard position are all defined by comparing each player with another, and cannot be computed from only one player. A problem I ran into was when I tried to combine the two stats of players who had played in the same game, so it was needed to store each player to check for that edge case.

**Team facts live in their own table -** Only because it contains information on weather a team won the match, how many rounds were won or lost. Better than storing the information per player as the player can have a foreign key which maps to a row. Only stored twice per match.

**Raw responses are archived as a compressed BLOB -** Each response includes round-by-round kills, and even the co-ordinates of the players on the map which might be needed later incase I need it for new features, all of this adds up to about 500 KB of storage. Storing the raw response compressed keeps this information recoverable without a schema for every round. Another good reason is because the API only returns recent matches and anything that is not captured at ingestion is gone for good.

**Derived numbers keep full precision, and rounding happens at display -** Aggregation layer returns non-rounded values, such as a win rate of 51.73913, and I have decided to keep the rounding separate as it means the number can no longer be used to calculate other statistics in the future. So the rounding only takes place in the terminal output and the future dashboard templates.

**The combined view counts matches and not player appearances -** After testing the edge-case where a user's connected accounts share the same match, I found out that distinct 493 competitive matches were played, and 615 appearances were documented , meaning there were some matches which had more than one of the connected account playing in that game. So instead of counting player appearances we count the number of distinct matches in the performances table.

**Timestamps are stored in UTC and converted at display -** Rare edge case where, account data showed games played when day-light saving happened this autumn (October 2026), it was recorded that two games were played at 01:30. As a result the information to disambiguate was lost at write time. They are stored as ISO 8601 text, which sorts lexicographically in the same order as it sorts chronologically. A date range filter is therefore just a plain string comparison with no parsing needed.

**Writes are idempotent -** Ingestion re-fetches matches it has already seen on every run, because a completed match is immutable, so even if a difference in a few stats rows changing is tried to be ingested again with the same primary key |`(match_id, puuid)`| nothing will change.

**Every queue is stored and filtered in queries -** A deathmatch has no rounds and no winning team, so ingesting the kill death ratio and the average combat score infects the players stats with bad and inaccurate data. 

**Config errors are typed whether retrying can help or not -** Errors such as a 404 error on a Riot ID is a permanent issue and needs the config fixed, so it raises immediately and that account is skipped while the rest continue. A 429 or a 5xx error is transient, so it is retried without doubling backoff. A rejected key stops the whole run, since every remaining request will fail without a valid API key.

**Rate limiting reads the server's own counters rather than only pacing -**The free tier for the API allows 30 requests per minute, and a nice feature I found is that the API reports the remaining quota and the seconds until that window resets on every response. The current client spaces requests 2.2 seconds apart, which is 27 a minute rather than exactly 30 to allow breathing space for each request. Additionally, it waits for the however long the `Retry-After` header states before making another request.

**Round-level facts are stored, and summed onto each match row too -** `rounds` and `round_performances` hold one row per round and per player per round, from which KAST, aces, flawless rounds and the attack/defence split come. Their per-match sums are also stored on `performances`, so the headline queries still read one row per appearance and never multiply a match by its rounds; a check across every account and act confirms the two agree exactly. Surrendered rounds are not stored, since the API lists forfeited rounds that were never played. Which team attacked is inferred from plants and the half-time swap, because the API only started recording it in late 2026; the rule agrees with every plant and every recorded side in all 493 competitive matches.

**Weapons are counted two ways, kept apart -** `weapon_kills` holds the enemies each player killed with each weapon in each match, and `round_performances.weapon` the weapon they carried each round. They answer different questions: a Sheriff with few kills can still be carried through many lost eco rounds. In `--split weapon`, rounds, rnd%, kpr and adr cover the rounds a weapon was carried in and count every kill and all damage in them, whichever weapon made it. Kills are keyed by a weapon's name, not its id, because abilities share their slot's id: every ultimate kill arrives as id `Ultimate`, whoever's ultimate it was. Weapon kills sum exactly to the API's kill count in all 4,930 competitive player-matches.

**Roles come from a config file, applied after matches are stored -** No match response says which role an agent is, so `agents.toml` holds them, taken from valorant-api.com's agent list. Unlike maps, roles are only given to agents a stored match contains, so an agent nobody has played has no row, and a rebuild still reproduces the old file exactly. An agent without a role is counted as Unknown in `--split role` rather than dropped, so the roles always add up to the headline; a check across every account and act confirms they do.

**Ingestion stops by each account's own history, not by what is stored -** The first version stopped at the first page of 10 matches that were all stored. Accounts that queue together store each other's games, though, so a page of games shared with an account ingested earlier looked caught up while solo games behind it were never fetched: 11 of one account's games in an act went missing, found by comparing with Tracker.gg map by map. Now each account keeps `synced_through`, the start time of the newest match its own history returned on its last finished run, and a page only ends the run once it is all stored and reaches back to that time. A run that gives up or hits the page cap leaves it unchanged, so the next one looks again. A rebuild carries it over.

**Date ranges compare stored text, so the bounds are written to match it -** `started_at` is kept as the API sends it, UTC with a fraction of a second trimmed to 1 to 3 digits (`...:21.38Z`, `...:04.821Z`). Every bound is turned into UTC with whole seconds and no suffix (`2026-10-01T00:00:00`), and in that form a text comparison puts every stored time in the right second, whatever its fraction's length. A bound with a fraction of its own could not be compared that way, so it is refused. Month-by-month ranges add back up to the headline in every account and act.

**No extra indexes yet, chosen by measurement -** I timed every query the report and the export run on a copy of the real database, 773 matches and 125,683 rows of per-round stats, then again with each candidate index. Without any, the report's views take 0.2 to 3 ms, attack/defence and weapons over every act about 30 ms, and the whole D1 export about 280 ms. An index on `performances(puuid)` made the every-act views a little faster, but SQLite then started the per-act queries from it, reading an account's rows across every act and discarding most of them, which made the export about 2.5 times slower (280 to 720 ms). `round_performances(puuid)` did the same to the per-round queries, the export reaching about 1.1 s. `matches(started_at)` made no difference, date ranges included, and `matches(queue_id, season, started_at)` saved about 25 ms on the export while slowing the headline and totals, too little to be worth keeping. So none were added. `performances(puuid)` should pay off once many users' matches make one account a small slice of the table, so it gets measured again then.

**Planner statistics are refreshed after every write -** `ANALYZE` stores row counts so SQLite picks a sensible order to join the tables in. It is the biggest single speed-up in the project: run at the end of `ingest` and `rebuild`, it took the export from 326 ms to 59 ms on the same data. Ranking only the tracked accounts in `standings`, instead of all ten players and then discarding nine, took it from about 390 ms to 326 ms, and together with a freshly rebuilt file the export is now 34 ms.

---

## Verification

The aggregation was checked against Tracker.gg for one account over one act, ten competitive matches.

| metric | this project | Tracker.gg |
| --- | --- | --- |
| matches | 10 | 10 |
| wins | 6 | 6 |
| win rate | 60.0% | 60.0% |
| K/D | 0.97 | 0.97 |
| ACS | 194.1 | 194.1 |
| headshot % | 21.8% | 21.8% |
| ADR | 129.4 | 129.4 |

All seven agree exactly.

ADR used to read 129.7, 0.3 high. ACS divides by the same round count and agreed to the decimal, so the difference had to be in the damage total. The API's match-level `damage.dealt` is not enemy damage: across every competitive player-match in the archive it equals enemy plus teammate damage in 88% of cases, and in another 8% it also includes damage players did to themselves. Tracker counts enemy damage only. ADR and DDΔ are now summed from each round's damage events, counting hits on the other team only, which gives 129.43 for this slice, 129.4 at display.

An earlier check covered only the 50 matches archived at the time and left 0.03% unexplained; with all 10 matches of this slice archived, nothing is left over. The API also reports `behavior.friendly_fire.outgoing`, which would have measured the difference directly, but it is 0 for every player in every stored match.

---

## Data constraints

The API serves a window of recent matches rather than career history. Measured across three accounts, that window holds 200 to 400 matches each, reaching back to August 2024.

An earlier version of this section claimed the first ingestion run captured the only backfill that would ever exist. That was wrong. It came from a shell loop that read rate-limit error bodies as empty pages, because `jq '.data | length'` prints `0` for `null`, so an error and the end of the history looked identical.

Matches do leave the window eventually, so each raw response is still archived at ingestion and `load_archive` can replay saved pages with no network calls. A run that fails unnoticed for two weeks is now recoverable, because those matches are still inside the window. Reliability of the data ingested matters since a silent partial failure produces aggregates that are wrong without looking wrong.

**The window is not complete, even inside its dates.** For the alchemist#fmab in act e11a5, Tracker.gg shows 85 competitive matches and this database 75. Map by map, 11 games are missing (3 wins, 8 losses), and one Summit draw is counted by both. A full sweep returned exactly the 249 matches the API lists for that account, all already stored, and none were unavailable, so the API's list simply leaves those games out. Asked by id, through both the v4 and v2 single-match endpoints, the API answers "match not found" for them too. So they cannot be fetched from this API at all, and that account's e11a5 figures are short by those games. `manage.py ingest --match` stays for any game the list skips but the API still holds. Riot's own API, in Phase 3, should not have this gap.

---

## Project layout

**The pipeline**, in the order the data moves through it:

| | |
|---|---|
| `config.py` | loads the config files and the API key |
| `api.py` | HTTP client: rate limiting, retries, typed errors |
| `resolve.py` | resolves accounts to PUUIDs |
| `ingest.py` | fetches matches and stores them |
| `rebuild.py` | rebuilds the database from its archive of raw responses |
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

If you are reading the code, start with `ingest.py` for how matches are fetched and stored, then `db.py` for the aggregation queries and the counting rule they implement.

---
