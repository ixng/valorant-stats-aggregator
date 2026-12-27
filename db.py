from datetime import date, datetime, timezone

from django.db import connections, transaction

# ----------------------------------------------------------------------------
# Connection
#
# Every query goes through Django's connection, so the pipeline, the commands,
# the dashboard and the tests share one, and a second database is only a
# second alias (rebuild uses one). The schema is the migrations' job, in
# matches/migrations, not this module's.
#
# Placeholders are %(name)s, which Django translates for SQLite and which
# PostgreSQL reads as it is. A literal % in a statement that takes parameters
# has to be written %%.
# ----------------------------------------------------------------------------


def connect(alias="default"):
    """Return Django's connection to the database configured under alias.

    Django opens it on first use and keeps it for the process, so there is
    nothing to close.
    """
    return connections[alias]


def atomic(conn):
    """A transaction on conn: everything inside is committed together or not at all.

    Outside one, Django commits every statement as it runs.
    """
    return transaction.atomic(using=conn.alias)


def fetch_all(conn, sql, params=None):
    """Run a query and return every row as a dict keyed by column name."""
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def fetch_one(conn, sql, params=None):
    """Run a query and return its first row as a dict, or None if it has none."""
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone()
        if row is None:
            return None
        names = [column[0] for column in cursor.description]
        return dict(zip(names, row, strict=True))


def fetch_value(conn, sql, params=None):
    """Run a query and return the first column of its first row, or None."""
    row = fetch_one(conn, sql, params)
    return None if row is None else next(iter(row.values()))


def execute(conn, sql, params=None):
    """Run one statement that returns no rows."""
    with conn.cursor() as cursor:
        cursor.execute(sql, params)


def execute_many(conn, sql, rows):
    """Run one statement once per row of parameters. Does nothing for no rows."""
    rows = list(rows)
    if rows:
        with conn.cursor() as cursor:
            cursor.executemany(sql, rows)


def refresh_statistics(conn):
    """Record row counts per table and index, so the query planner chooses well.

    Without them SQLite guesses, and on this data it guesses badly for the
    per-act queries: measured on 647 matches, the D1 export took 326 ms before
    and 59 ms after. The counts go in SQLite's own sqlite_stat1 table and no
    data is touched. They are a snapshot, so this runs after every write that
    changes table sizes much: the end of ingestion and of a rebuild.

    SQLite only. PostgreSQL keeps its statistics up to date by itself, so on
    any other database this does nothing.
    """
    if conn.vendor == "sqlite":
        execute(conn, "ANALYZE")


# ----------------------------------------------------------------------------
# Accounts
# ----------------------------------------------------------------------------


def find_puuid(conn, name, tag):
    """Return the PUUID for this name and tag, or None if there's no matching row."""
    return fetch_value(
        conn,
        "SELECT puuid FROM accounts WHERE name = %(name)s AND tag = %(tag)s",
        {"name": name, "tag": tag},
    )


def all_accounts(conn):
    """Return every stored account, ordered by name so output is stable."""
    return fetch_all(conn, "SELECT name, tag, puuid FROM accounts ORDER BY name")


def save_account(conn, puuid, name, tag):
    """Saves an new account to the accounts database, however if the puuid already exists it only updates the name and tag on that account"""
    execute(
        conn,
        "INSERT INTO accounts (puuid, name, tag) "
        "VALUES (%(puuid)s, %(name)s, %(tag)s) "
        "ON CONFLICT (puuid) DO UPDATE SET name = %(name)s, tag = %(tag)s",
        {"puuid": puuid, "name": name, "tag": tag},
    )


def synced_through(conn, puuid):
    """Return the account's synced_through time, or None if no run has finished for it."""
    return fetch_value(
        conn,
        "SELECT synced_through FROM accounts WHERE puuid = %(puuid)s",
        {"puuid": puuid},
    )


def set_synced_through(conn, puuid, started_at):
    """Record how far back this account's own history is known to be stored."""
    execute(
        conn,
        "UPDATE accounts SET synced_through = %(started_at)s WHERE puuid = %(puuid)s",
        {"puuid": puuid, "started_at": started_at},
    )


# ----------------------------------------------------------------------------
# Ingest runs, for the dashboard's status page
# ----------------------------------------------------------------------------


def utc_now():
    """The current UTC time as ISO 8601 text to the microsecond, e.g. 2026-12-20T20:09:45.123456Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def start_ingest_run(conn, started_at, mode):
    """Record that a run began. mode is sweep, full or match."""
    execute(
        conn,
        "INSERT INTO ingest_runs (started_at, mode) VALUES (%(started_at)s, %(mode)s)",
        {"started_at": started_at, "mode": mode},
    )


def finish_ingest_run(conn, started_at, finished_at, new_matches, failed_accounts):
    """Record how the run that began at started_at ended."""
    execute(
        conn,
        "UPDATE ingest_runs SET finished_at = %(finished_at)s, "
        "new_matches = %(new_matches)s, failed_accounts = %(failed_accounts)s "
        "WHERE started_at = %(started_at)s",
        {
            "started_at": started_at,
            "finished_at": finished_at,
            "new_matches": new_matches,
            "failed_accounts": failed_accounts,
        },
    )


def ingest_runs(conn, limit=10):
    """Return the latest runs, newest first. finished_at is None for one that never ended."""
    return fetch_all(
        conn,
        "SELECT started_at, finished_at, mode, new_matches, failed_accounts "
        "FROM ingest_runs ORDER BY started_at DESC LIMIT %(limit)s",
        {"limit": limit},
    )


def account_status(conn):
    """Return each tracked account's sync point, newest stored match and match count.

    Counts every queue, since this answers "is ingestion keeping up", not a
    stats question. newest_match is None for an account with nothing stored.
    """
    return fetch_all(
        conn,
        "SELECT a.name, a.tag, a.puuid, a.synced_through, "
        "MAX(m.started_at) AS newest_match, COUNT(m.match_id) AS matches "
        "FROM accounts a "
        "LEFT JOIN performances p ON p.puuid = a.puuid "
        "LEFT JOIN matches m ON m.match_id = p.match_id "
        "GROUP BY a.name, a.tag, a.puuid, a.synced_through "
        "ORDER BY a.name",
    )


# ----------------------------------------------------------------------------
# Maps written from the config
# ----------------------------------------------------------------------------


def prefill_map(conn, map_id, name):
    execute(
        conn,
        "INSERT INTO maps (map_id,name,is_standard_map) "
        "VALUES (%(map_id)s, %(name)s, 1) "
        "ON CONFLICT (map_id) DO UPDATE SET is_standard_map = 1 ",
        {"map_id": map_id, "name": name},
    )


def prefill_maps(conn, maps):
    with atomic(conn):
        for map_id, name in maps:
            prefill_map(conn, map_id, name)


# ----------------------------------------------------------------------------
# Agent roles written from the config
# ----------------------------------------------------------------------------


def set_agent_roles(conn, agents):
    """Give every stored agent its role from agents.toml.

    Only agents already stored are touched: unlike maps, an agent nobody has
    played has no row to show, and adding one would make a rebuild differ from
    the file it rebuilds. So this runs after matches are stored, which is also
    what gives an agent first seen in this run its role. The name stays the
    one the API gave, and insert_agents never sets a role, so a match stored
    later cannot clear one.
    """
    with atomic(conn):
        execute_many(
            conn,
            "UPDATE agents SET role = %(role)s WHERE agent_id = %(agent_id)s",
            [{"agent_id": agent_id, "role": role} for agent_id, _, role in agents],
        )


def agents_without_role(conn, queue_id="competitive"):
    """Return the names of agents a tracked account played in this queue with no role.

    What ingest.py warns about: an agent released since agents.toml was last
    updated, whose matches --split role can only file under Unknown.
    """
    rows = fetch_all(
        conn,
        "SELECT DISTINCT agents.name FROM agents "
        "JOIN performances p ON p.agent_id = agents.agent_id "
        "JOIN accounts a ON a.puuid = p.puuid "
        "JOIN matches m ON m.match_id = p.match_id "
        "WHERE agents.role IS NULL AND m.queue_id = %(queue_id)s "
        "ORDER BY agents.name",
        {"queue_id": queue_id},
    )
    return [row["name"] for row in rows]


# ----------------------------------------------------------------------------
# Match writes, in the order the foreign keys require
# ----------------------------------------------------------------------------


def insert_map(conn, row):
    execute(
        conn,
        "INSERT INTO maps (map_id,name, is_standard_map) "
        "VALUES (%(map_id)s, %(name)s, %(is_standard_map)s) "
        "ON CONFLICT (map_id) DO NOTHING",
        row,
    )


def insert_queue(conn, row):
    execute(
        conn,
        "INSERT INTO queues (queue_id ,mode_type, name) "
        "VALUES (%(queue_id)s, %(mode_type)s, %(name)s) "
        "ON CONFLICT (queue_id) DO NOTHING",
        row,
    )


def insert_agents(conn, rows):
    execute_many(
        conn,
        "INSERT INTO agents (agent_id, name) "
        "VALUES (%(agent_id)s, %(name)s) "
        "ON CONFLICT (agent_id) DO NOTHING ",
        rows,
    )


def insert_tiers(conn, rows):
    execute_many(
        conn,
        "INSERT INTO tiers (tier_id, name) "
        "VALUES (%(tier_id)s, %(name)s) "
        "ON CONFLICT (tier_id) DO NOTHING",
        rows,
    )


def insert_match(conn, row):
    """Insert one match. Does nothing if it is already stored, since a finished match never changes."""
    execute(
        conn,
        "INSERT INTO matches (match_id, map_id, queue_id, started_at, season) "
        "VALUES (%(match_id)s, %(map_id)s, %(queue_id)s, %(started_at)s, %(season)s) "
        "ON CONFLICT (match_id) DO NOTHING ",
        row,
    )


def insert_match_archive(conn, row):
    execute(
        conn,
        "INSERT INTO match_archives (match_id,raw)"
        "VALUES (%(match_id)s, %(raw)s)"
        "ON CONFLICT (match_id) DO NOTHING",
        row,
    )


def insert_teams(conn, rows):
    execute_many(
        conn,
        "INSERT INTO teams (match_id, team_id, rounds_won, rounds_lost, won) "
        "VALUES (%(match_id)s, %(team_id)s, %(rounds_won)s, %(rounds_lost)s, %(won)s) "
        "ON CONFLICT (match_id,team_id) DO NOTHING",
        rows,
    )


def insert_performances(conn, rows):
    """Insert the player rows for one match. Skips any already stored."""
    execute_many(
        conn,
        "INSERT INTO performances (match_id, puuid, team_id, agent_id, score, kills, deaths, assists, first_bloods, headshots, bodyshots, legshots, damage_dealt, damage_received, damage_enemy, damage_received_enemy, kast_rounds, aces, flawless_rounds, account_level, tier_id) "
        "VALUES (%(match_id)s, %(puuid)s, %(team_id)s, %(agent_id)s, %(score)s, %(kills)s, %(deaths)s, %(assists)s, %(first_bloods)s, %(headshots)s, %(bodyshots)s, %(legshots)s, %(damage_dealt)s, %(damage_received)s, %(damage_enemy)s, %(damage_received_enemy)s, %(kast_rounds)s, %(aces)s, %(flawless_rounds)s, %(account_level)s, %(tier_id)s) "
        "ON CONFLICT (match_id, puuid) DO NOTHING ",
        rows,
    )


ROUND_COLUMNS = (
    "match_id",
    "round_number",
    "winning_team",
    "result",
    "ceremony",
    "attacking_team",
    "planted",
    "plant_site",
    "defused",
)

ROUND_PERFORMANCE_COLUMNS = (
    "match_id",
    "round_number",
    "puuid",
    "score",
    "kills",
    "deaths",
    "assists",
    "headshots",
    "bodyshots",
    "legshots",
    "damage_enemy",
    "damage_received_enemy",
    "survived",
    "traded",
    "kast",
    "ace",
    "loadout_value",
    "weapon",
    "was_afk",
)

WEAPON_KILL_COLUMNS = ("match_id", "puuid", "weapon", "weapon_type", "kills")


def _insert_all(conn, table, columns, keys, rows):
    """INSERT with ON CONFLICT DO NOTHING, built from a fixed column list."""
    names = ", ".join(columns)
    values = ", ".join(f"%({column})s" for column in columns)
    execute_many(
        conn,
        f"INSERT INTO {table} ({names}) VALUES ({values}) "
        f"ON CONFLICT ({', '.join(keys)}) DO NOTHING",
        rows,
    )


def insert_rounds(conn, rows):
    _insert_all(conn, "rounds", ROUND_COLUMNS, ("match_id", "round_number"), rows)


def insert_round_performances(conn, rows):
    keys = ("match_id", "round_number", "puuid")
    _insert_all(conn, "round_performances", ROUND_PERFORMANCE_COLUMNS, keys, rows)


def insert_weapon_kills(conn, rows):
    keys = ("match_id", "puuid", "weapon")
    _insert_all(conn, "weapon_kills", WEAPON_KILL_COLUMNS, keys, rows)


# ----------------------------------------------------------------------------
# Match reads
# ----------------------------------------------------------------------------


def known_match_ids(conn, match_ids):
    """Return the subset of these match ids already stored.

    Builds one placeholder per id, so the ids themselves still go through execute
    as parameters and nothing from the data reaches the SQL text.
    """
    if not match_ids:
        return set()

    params = {f"id_{position}": match_id for position, match_id in enumerate(match_ids)}
    placeholders = ", ".join(f"%({name})s" for name in params)
    rows = fetch_all(
        conn, f"SELECT match_id FROM matches WHERE match_id IN ({placeholders})", params
    )
    return {row["match_id"] for row in rows}


def account_filter(puuids, column="p.puuid"):
    """Return (clause, params) narrowing a query to a chosen set of accounts.

    None means every tracked account and adds nothing. Any other iterable means
    exactly those accounts, and an empty one means none: it matches no rows
    rather than falling back to everyone, so an empty selection cannot quietly
    show the whole history.

    One named placeholder per PUUID, so the values still go through execute as
    parameters and only generated names reach the SQL text. Named, because the
    queries already bind %(queue_id)s and %(season)s, and one statement cannot
    mix named and positional placeholders.

    A bare string is refused: it iterates by character, so one PUUID in place
    of a list would build a 36-way IN of single characters and match nothing.
    """
    if puuids is None:
        return "", {}
    if isinstance(puuids, (str, bytes)):
        raise TypeError(
            f"puuids must be a collection of PUUIDs or None, not a bare string: "
            f"pass [{puuids!r}]"
        )

    params = {f"puuid_{position}": puuid for position, puuid in enumerate(puuids)}
    if not params:
        return "AND 1 = 0 ", {}
    placeholders = ", ".join(f"%({name})s" for name in params)
    return f"AND {column} IN ({placeholders}) ", params


def time_bound(value):
    """Return a start or end bound in the form match times compare against, or None.

    value is None, a date, a datetime, or ISO text of either ("2026-09-01",
    "2026-09-01T18:00", "2026-09-01T18:00:00+01:00"). A date means midnight
    UTC, and a datetime with no offset is read as UTC.

    started_at is stored as the API sends it: UTC text whose fraction of a
    second varies in length ("...:21.38Z", "...:04.821Z") but is always there.
    Comparing it as text with a bound in the same layout and whole seconds,
    with no suffix, orders it correctly: "2026-09-01T18:00:00.3Z" sorts after
    "2026-09-01T18:00:00", and so does every match in that second. A bound with
    a fraction of its own would not, so one is refused rather than misread.
    """
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(
                f"{value!r} is not a date or time, expected e.g. 2026-09-01 "
                "or 2026-09-01T18:00"
            ) from None
    elif isinstance(value, date) and not isinstance(value, datetime):
        value = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)

    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    if value.microsecond:
        raise ValueError(
            f"{value.isoformat()} has a fraction of a second; bounds are whole seconds"
        )
    return value.strftime("%Y-%m-%dT%H:%M:%S")


# Which matches count, shared by every query below: an act, and a time range
# that includes start and excludes end, so consecutive ranges never share a
# match. Any of the three can be None, which leaves it out.
SCOPE = (
    "AND (%(season)s IS NULL OR m.season = %(season)s) "
    "AND (%(start)s IS NULL OR m.started_at >= %(start)s) "
    "AND (%(end)s IS NULL OR m.started_at < %(end)s) "
)


def scope(season=None, start=None, end=None):
    """Return the parameters SCOPE binds, with the bounds read by time_bound."""
    return {"season": season, "start": time_bound(start), "end": time_bound(end)}


# damage and damage_received are enemy-only, summed from the round damage
# events. The API's match-level damage.dealt also counts teammates and often
# the player's own damage; enemy-only is what Tracker.gg shows, and matches it
# to the decimal (see DESIGN.md, Verification). The API's figures stay stored as
# damage_dealt and damage_received.
TOTALS = (
    "COUNT(DISTINCT m.match_id) AS matches, "
    "COUNT(DISTINCT CASE WHEN t.won = 1 THEN m.match_id END) AS wins, "
    "SUM(p.kills) AS kills, "
    "SUM(p.deaths) AS deaths, "
    "SUM(p.assists) AS assists, "
    "SUM(p.score) AS score, "
    "SUM(p.damage_enemy) AS damage, "
    "SUM(p.damage_received_enemy) AS damage_received, "
    "SUM(p.kast_rounds) AS kast_rounds, "
    "SUM(p.aces) AS aces, "
    "SUM(p.flawless_rounds) AS flawless_rounds, "
    "SUM(p.headshots) AS headshots, "
    "SUM(p.bodyshots) AS bodyshots, "
    "SUM(p.legshots) AS legshots, "
    "SUM(p.first_bloods) AS first_bloods, "
    "SUM(t.rounds_won + t.rounds_lost) AS rounds "
)

# The joins and filters every aggregate shares. The accounts join is what keeps
# the nine untracked players in each match out of the totals. {accounts} is
# account_filter's clause. A None filter matches everything, so callers pass
# only what they want narrowed.
FROM_AND_WHERE = (
    "FROM performances p "
    "JOIN accounts a ON a.puuid = p.puuid "
    "JOIN matches m ON m.match_id = p.match_id "
    "JOIN teams t ON (t.match_id, t.team_id) = (p.match_id, p.team_id) "
    "{join}"
    "WHERE m.queue_id = %(queue_id)s "
    "{accounts}"
    f"{SCOPE}"
)


def headline_stats(
    conn, puuids=None, queue_id="competitive", season=None, start=None, end=None
):
    """Return the raw totals for these matches.

    puuids picks the accounts combined, as account_filter reads it: None for
    every tracked account. season None means every act. start and end limit
    the matches to a time range, as time_bound reads them: start included,
    end not.
    """

    accounts, params = account_filter(puuids)
    return fetch_one(
        conn,
        f"SELECT {TOTALS} {FROM_AND_WHERE.format(join='', accounts=accounts)}",
        {"queue_id": queue_id, **scope(season, start, end), **params},
    )


SPLITS = {
    "agent": {
        "join": "JOIN agents ON agents.agent_id = p.agent_id ",
        "group": "agents.name",
        "label": "agents.name",
    },
    "map": {
        "join": "JOIN maps ON maps.map_id = m.map_id ",
        "group": "maps.name",
        "label": "maps.name",
    },
    # An agent with no role yet is grouped as Unknown rather than dropped, so
    # the roles still cover every match the headline does.
    "role": {
        "join": "JOIN agents ON agents.agent_id = p.agent_id ",
        "group": "COALESCE(agents.role, 'Unknown')",
        "label": "COALESCE(agents.role, 'Unknown')",
    },
    # The two trends run oldest first rather than most played first. Months
    # are UTC calendar months, read straight off the stored time.
    "month": {
        "join": "",
        "group": "substr(m.started_at, 1, 7)",
        "label": "substr(m.started_at, 1, 7)",
        "order": "split_value",
    },
    # Act codes do not sort as text ("e9" > "e11"), so acts go by when they
    # were first played, as in seasons.
    "act": {
        "join": "",
        "group": "m.season",
        "label": "m.season",
        "order": "MIN(m.started_at)",
    },
}

# Most played first, for any split that does not set its own order.
SPLIT_ORDER = "matches DESC"


def split_stats(
    conn, split, puuids=None, queue_id="competitive", season=None, start=None, end=None
):
    """Return one row of totals per value of the split: per agent, map, month...

    split is a key of SPLITS. The same two grains and filters as headline_stats
    apply. Rows come most played first, except the trends, which come oldest
    first. Ties go by name.
    """

    if split not in SPLITS:
        raise ValueError(f"unknown split {split!r}, expected one of {sorted(SPLITS)}")

    parts = SPLITS[split]
    accounts, params = account_filter(puuids)

    return fetch_all(
        conn,
        f"SELECT {parts['label']} AS split_value, {TOTALS} "
        f"{FROM_AND_WHERE.format(join=parts['join'], accounts=accounts)}"
        f"GROUP BY {parts['group']} "
        f"ORDER BY {parts.get('order', SPLIT_ORDER)}, split_value ",
        {"queue_id": queue_id, **scope(season, start, end), **params},
    )


def seasons(conn, queue_id="competitive"):
    """Return every act with stored matches in this queue, newest first.

    Act codes look like "e11a5", which does not sort as text ("e9" > "e11"), so
    the order comes from the matches themselves.
    """
    return fetch_all(
        conn,
        "SELECT season, COUNT(*) AS matches, "
        "MIN(started_at) AS first_played, MAX(started_at) AS last_played "
        "FROM matches "
        "WHERE queue_id = %(queue_id)s "
        "GROUP BY season ORDER BY last_played DESC",
        {"queue_id": queue_id},
    )


def standings(conn, puuids=None, season=None, start=None, end=None):
    """Return each tracked account's current rank, peak rank and level.

    One row per account, never a combined row: a rank is neither a sum nor an
    average, so there is nothing to pool. Ordered by name, like all_accounts.

    Rank comes from competitive matches only, since every other queue reports
    tier 0. The API records the tier a player held going into a match, so the
    current rank is the one held at the start of the latest stored match. With
    a season, both ranks and the level are as of that act; without one, peak is
    the highest in all stored history. start and end narrow it the same way:
    with an end, the ranks are as they stood then. puuids selects accounts as
    in headline_stats.

    Level is read from any queue, skipping the 0 the API sends for some
    matches. Columns are None for an account with nothing in range.

    Window functions rather than SQLite's bare-column MAX, which PostgreSQL
    does not accept. Both subqueries keep only the chosen tracked accounts
    before ranking: ranking every player in every match first, then discarding
    nine in ten, was most of the export's running time.
    """
    accounts, params = account_filter(puuids, column="a.puuid")
    players, _ = account_filter(puuids)
    # Joined to accounts so the nine untracked players in each match are never
    # ranked, the same join that keeps them out of headline_stats.
    tracked = "JOIN accounts tracked ON tracked.puuid = p.puuid "
    return fetch_all(
        conn,
        "WITH ranked AS ("
        "  SELECT p.puuid, p.tier_id, "
        "  ROW_NUMBER() OVER (PARTITION BY p.puuid "
        "    ORDER BY m.started_at DESC, m.match_id DESC) AS recency, "
        "  ROW_NUMBER() OVER (PARTITION BY p.puuid "
        "    ORDER BY p.tier_id DESC, m.started_at DESC) AS height "
        "  FROM performances p JOIN matches m ON m.match_id = p.match_id "
        f"  {tracked}"
        "  WHERE m.queue_id = 'competitive' "
        f"  {players}"
        f"  {SCOPE}"
        "), levelled AS ("
        "  SELECT p.puuid, p.account_level, "
        "  ROW_NUMBER() OVER (PARTITION BY p.puuid "
        "    ORDER BY m.started_at DESC, m.match_id DESC) AS recency "
        "  FROM performances p JOIN matches m ON m.match_id = p.match_id "
        f"  {tracked}"
        "  WHERE p.account_level > 0 "
        f"  {players}"
        f"  {SCOPE}"
        ") "
        "SELECT a.name, a.tag, a.puuid, "
        "current.tier_id AS current_tier_id, current_tier.name AS current_tier, "
        "peak.tier_id AS peak_tier_id, peak_tier.name AS peak_tier, "
        "levelled.account_level AS level "
        "FROM accounts a "
        "LEFT JOIN ranked current ON current.puuid = a.puuid AND current.recency = 1 "
        "LEFT JOIN tiers current_tier ON current_tier.tier_id = current.tier_id "
        "LEFT JOIN ranked peak ON peak.puuid = a.puuid AND peak.height = 1 "
        "LEFT JOIN tiers peak_tier ON peak_tier.tier_id = peak.tier_id "
        "LEFT JOIN levelled ON levelled.puuid = a.puuid AND levelled.recency = 1 "
        f"WHERE 1 = 1 {accounts}"
        "ORDER BY a.name",
        {**scope(season, start, end), **params},
    )


def side_stats(
    conn, puuids=None, queue_id="competitive", season=None, start=None, end=None
):
    """Return one row of round totals for attack and one for defence.

    Rounds, not matches, are the unit: a match is played on both sides. A
    round two chosen accounts played together counts once for each, the same
    per-appearance grain as rounds in headline_stats. Rounds whose side could
    not be worked out are left out (see ingest.attacking_teams).
    """
    accounts, params = account_filter(puuids)
    return fetch_all(
        conn,
        "SELECT CASE WHEN r.attacking_team = p.team_id "
        "THEN 'attack' ELSE 'defence' END AS side, "
        "COUNT(*) AS rounds, "
        "SUM(CASE WHEN r.winning_team = p.team_id THEN 1 ELSE 0 END) AS rounds_won, "
        "SUM(rp.kills) AS kills, "
        "SUM(rp.deaths) AS deaths, "
        "SUM(rp.assists) AS assists, "
        "SUM(rp.score) AS score, "
        "SUM(rp.damage_enemy) AS damage, "
        "SUM(rp.damage_received_enemy) AS damage_received, "
        "SUM(rp.kast) AS kast_rounds, "
        "SUM(rp.headshots) AS headshots, "
        "SUM(rp.bodyshots) AS bodyshots, "
        "SUM(rp.legshots) AS legshots "
        "FROM round_performances rp "
        "JOIN performances p ON (p.match_id, p.puuid) = (rp.match_id, rp.puuid) "
        "JOIN accounts a ON a.puuid = p.puuid "
        "JOIN matches m ON m.match_id = p.match_id "
        "JOIN rounds r ON (r.match_id, r.round_number) = (rp.match_id, rp.round_number) "
        "WHERE m.queue_id = %(queue_id)s "
        f"{accounts}"
        f"{SCOPE}"
        "AND r.attacking_team IS NOT NULL "
        "GROUP BY side ORDER BY side",
        {"queue_id": queue_id, **scope(season, start, end), **params},
    )


def weapon_stats(
    conn, puuids=None, queue_id="competitive", season=None, start=None, end=None
):
    """Return one row per weapon: kills made with it, and rounds it was carried in.

    The two answer different questions, so they are kept apart. kills are the
    enemies killed with the weapon, from weapon_kills. rounds, rounds_won,
    round_kills and damage cover the rounds the player carried it, from
    round_performances, and count every kill and all damage in those rounds
    whichever weapon made them. Abilities, the spike and falls have kills but
    are never carried; a weapon carried but never killed with has rounds and no
    kills. Rounds with no recorded weapon are left out.

    Both halves are per appearance, like rounds in headline_stats, and take the
    same filters. weapon_type comes from the kills, and is "Weapon" for a weapon
    only ever carried, since the economy only records guns.
    """
    accounts, params = account_filter(puuids)
    where = "WHERE m.queue_id = %(queue_id)s " f"{accounts}" f"{SCOPE}"
    return fetch_all(
        conn,
        "WITH killed AS ("
        "  SELECT wk.weapon, MIN(wk.weapon_type) AS weapon_type, "
        "  SUM(wk.kills) AS kills "
        "  FROM weapon_kills wk "
        "  JOIN performances p ON (p.match_id, p.puuid) = (wk.match_id, wk.puuid) "
        "  JOIN accounts a ON a.puuid = p.puuid "
        "  JOIN matches m ON m.match_id = p.match_id "
        f"  {where}"
        "  GROUP BY wk.weapon"
        "), carried AS ("
        "  SELECT rp.weapon, COUNT(*) AS rounds, "
        "  SUM(CASE WHEN r.winning_team = p.team_id THEN 1 ELSE 0 END) AS rounds_won, "
        "  SUM(rp.kills) AS round_kills, "
        "  SUM(rp.damage_enemy) AS damage "
        "  FROM round_performances rp "
        "  JOIN performances p ON (p.match_id, p.puuid) = (rp.match_id, rp.puuid) "
        "  JOIN accounts a ON a.puuid = p.puuid "
        "  JOIN matches m ON m.match_id = p.match_id "
        "  JOIN rounds r "
        "    ON (r.match_id, r.round_number) = (rp.match_id, rp.round_number) "
        f"  {where}"
        "  AND rp.weapon IS NOT NULL "
        "  GROUP BY rp.weapon"
        "), weapons AS (SELECT weapon FROM killed UNION SELECT weapon FROM carried) "
        "SELECT w.weapon, COALESCE(k.weapon_type, 'Weapon') AS weapon_type, "
        "COALESCE(k.kills, 0) AS kills, "
        "COALESCE(c.rounds, 0) AS rounds, "
        "COALESCE(c.rounds_won, 0) AS rounds_won, "
        "COALESCE(c.round_kills, 0) AS round_kills, "
        "COALESCE(c.damage, 0) AS damage "
        "FROM weapons w "
        "LEFT JOIN killed k ON k.weapon = w.weapon "
        "LEFT JOIN carried c ON c.weapon = w.weapon "
        "ORDER BY kills DESC, rounds DESC, w.weapon",
        {"queue_id": queue_id, **scope(season, start, end), **params},
    )


def agent_map_stats(
    conn, puuids=None, queue_id="competitive", season=None, start=None, end=None
):
    """Return one row of totals per agent and map played on it.

    The same totals, grains and filters as split_stats. Each match is on one
    map, so an agent's rows add up to its row in the agent split. Ordered by
    agent, then most played first; picking an agent's best map is left to
    stats.best_map.
    """
    accounts, params = account_filter(puuids)
    join = (
        "JOIN agents ON agents.agent_id = p.agent_id "
        "JOIN maps ON maps.map_id = m.map_id "
    )
    return fetch_all(
        conn,
        f"SELECT agents.name AS agent, maps.name AS map, {TOTALS} "
        f"{FROM_AND_WHERE.format(join=join, accounts=accounts)}"
        "GROUP BY agents.name, maps.name "
        "ORDER BY agents.name, matches DESC, maps.name",
        {"queue_id": queue_id, **scope(season, start, end), **params},
    )


def match_series(
    conn,
    puuids=None,
    queue_id="competitive",
    season=None,
    start=None,
    end=None,
    limit=20,
):
    """Return one row per appearance, newest first: who played what, and the totals.

    The totals are TOTALS for one appearance, so matches is 1, wins is 0 or 1,
    and stats.derive reads a row as it reads the headline. A match two chosen
    accounts played together gives one row for each. limit caps the rows;
    None returns them all. Takes the same filters as headline_stats.
    """
    if limit is not None and limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}")

    accounts, params = account_filter(puuids)
    join = (
        "JOIN agents ON agents.agent_id = p.agent_id "
        "JOIN maps ON maps.map_id = m.map_id "
    )
    # Every column here is fixed by the appearance, (match_id, puuid). They are
    # all grouped on, not only the key, because PostgreSQL refuses a bare
    # column that SQLite would accept.
    grouped = (
        "m.match_id, m.started_at, a.name, a.tag, p.puuid, agents.name, maps.name, "
        "t.rounds_won, t.rounds_lost"
    )
    return fetch_all(
        conn,
        "SELECT m.match_id, m.started_at, a.name, a.tag, p.puuid, "
        "agents.name AS agent, maps.name AS map, "
        "t.rounds_won AS team_rounds_won, t.rounds_lost AS team_rounds_lost, "
        f"{TOTALS} "
        f"{FROM_AND_WHERE.format(join=join, accounts=accounts)}"
        f"GROUP BY {grouped} "
        "ORDER BY m.started_at DESC, m.match_id DESC, a.name, a.tag "
        f"{'' if limit is None else 'LIMIT %(limit)s'}",
        {"queue_id": queue_id, **scope(season, start, end), **params, "limit": limit},
    )
