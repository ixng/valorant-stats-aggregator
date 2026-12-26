# Design notes

Why the project is built the way it is, how its figures were checked, and what the data cannot tell you. Setup is in the [README](README.md), and commands are in the [reference](REFERENCE.md).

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

**No extra indexes yet, chosen by measurement -** These timings are from SQLite, before the move to PostgreSQL, and have not been repeated there. I timed every query the report and the export run on a copy of the real database, 773 matches and 125,683 rows of per-round stats, then again with each candidate index. Without any, the report's views take 0.2 to 3 ms, attack/defence and weapons over every act about 30 ms, and the whole D1 export about 280 ms. An index on `performances(puuid)` made the every-act views a little faster, but SQLite then started the per-act queries from it, reading an account's rows across every act and discarding most of them, which made the export about 2.5 times slower (280 to 720 ms). `round_performances(puuid)` did the same to the per-round queries, the export reaching about 1.1 s. `matches(started_at)` made no difference, date ranges included, and `matches(queue_id, season, started_at)` saved about 25 ms on the export while slowing the headline and totals, too little to be worth keeping. So none were added. `performances(puuid)` should pay off once many users' matches make one account a small slice of the table, so it gets measured again then.

**Planner statistics are refreshed after every write -** `ANALYZE` stores row counts so SQLite picks a sensible order to join the tables in. It is the biggest single speed-up in the project: run at the end of `ingest` and `rebuild`, it took the export from 326 ms to 59 ms on the same data. Ranking only the tracked accounts in `standings`, instead of all ten players and then discarding nine, took it from about 390 ms to 326 ms, and together with a freshly rebuilt file the export is now 34 ms. This applies to SQLite only: PostgreSQL keeps its own statistics up to date, so there the step does nothing.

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

## Data constraints

Match data comes from the [HenrikDev unofficial VALORANT API](https://docs.henrikdev.xyz/valorant/general), because Riot's official VALORANT API does not issue personal keys and a multi-account tracker is not an approved production use case.

The API serves a window of recent matches rather than career history. Measured across three accounts, that window holds 200 to 400 matches each, reaching back to August 2024.

An earlier version of this section claimed the first ingestion run captured the only backfill that would ever exist. That was wrong. It came from a shell loop that read rate-limit error bodies as empty pages, because `jq '.data | length'` prints `0` for `null`, so an error and the end of the history looked identical.

Matches do leave the window eventually, so each raw response is still archived at ingestion and `load_archive` can replay saved pages with no network calls. A run that fails unnoticed for two weeks is now recoverable, because those matches are still inside the window. Reliability of the data ingested matters since a silent partial failure produces aggregates that are wrong without looking wrong.

**The window is not complete, even inside its dates.** For the alchemist#fmab in act e11a5, Tracker.gg shows 85 competitive matches and this database 75. Map by map, 11 games are missing (3 wins, 8 losses), and one Summit draw is counted by both. A full sweep returned exactly the 249 matches the API lists for that account, all already stored, and none were unavailable, so the API's list simply leaves those games out. Asked by id, through both the v4 and v2 single-match endpoints, the API answers "match not found" for them too. So they cannot be fetched from this API at all, and that account's e11a5 figures are short by those games. `manage.py ingest --match` stays for any game the list skips but the API still holds. Riot's own API, in Phase 3, should not have this gap.

## How the plan changed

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
