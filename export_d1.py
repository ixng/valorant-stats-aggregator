"""Write the stored aggregates out as SQL for Cloudflare D1.

Reads the local database through the same functions report.py uses, and writes
SQL to worker/stats.sql. Makes no network calls: pushing the file is a separate
step, so a bad export never reaches the published API.

Only the tracked accounts' own aggregates are written. No per-match rows and no
raw responses leave the machine.

Five tables, all dropped and made again from worker/schema.sql at the head of
every export, so a schema change needs no separate migration:

    totals     raw sums per account, act and split, every act as season ''
    sides      round sums for attack and defence; rounds, not matches, are the
               unit, so kept out of totals
    weapons    kills with each weapon and the rounds it was carried in
    standings  rank, peak rank and level per account and act; not sums, so
               kept out of totals, as standings() is kept out of headline_stats
    seasons    the acts with competitive matches, so the Worker can find the
               latest without sorting act codes, which do not sort as text

The match-by-match series and arbitrary date ranges stay local: the first is
one row per match, and the second needs one, while these are all sums.
"""

import sys

import config
import db

QUEUE_ID = "competitive"

# Stands for "every act" in the season column. Not NULL, because NULL never
# equals itself, so a primary key containing it would not stop duplicates.
EVERY_ACT = ""

TOTALS_COLUMNS = (
    "account",
    "season",
    "split_kind",
    "split_value",
    "split_detail",
    "position",
    "matches",
    "wins",
    "kills",
    "deaths",
    "assists",
    "score",
    "damage",
    "damage_received",
    "kast_rounds",
    "aces",
    "flawless_rounds",
    "headshots",
    "bodyshots",
    "legshots",
    "first_bloods",
    "rounds",
)

SIDES_COLUMNS = (
    "account",
    "season",
    "side",
    "rounds",
    "rounds_won",
    "kills",
    "deaths",
    "assists",
    "score",
    "damage",
    "damage_received",
    "kast_rounds",
    "headshots",
    "bodyshots",
    "legshots",
)

WEAPONS_COLUMNS = (
    "account",
    "season",
    "weapon",
    "weapon_type",
    "position",
    "kills",
    "rounds",
    "rounds_won",
    "round_kills",
    "damage",
)

STANDINGS_COLUMNS = (
    "account",
    "season",
    "current_tier_id",
    "current_tier",
    "peak_tier_id",
    "peak_tier",
    "level",
)

SEASONS_COLUMNS = ("season", "matches", "first_played", "last_played")

# The splits the Worker serves. Named rather than read from db.SPLITS, so a new
# split is not published until the Worker has a route for it. agent-map is
# written separately, from db.agent_map_stats.
PUBLISHED_SPLITS = ("agent", "map", "role", "month", "act")

# The key columns of totals; position and the sums follow.
KEY_COLUMNS = 5


def quote(value):
    """Return value as a SQL literal. Doubles single quotes in text."""
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def label(account):
    return f"{account['name']}#{account['tag']}"


def totals_row(account, season, split_kind, split_value, totals, detail="", position=0):
    """Return one row of values in TOTALS_COLUMNS order, or None if there is no data."""
    if not totals["matches"]:
        return None
    head = (account, season, split_kind, split_value, detail, position)
    return head + tuple(totals[c] for c in TOTALS_COLUMNS[KEY_COLUMNS + 1 :])


def acts(conn):
    """Return (season filter, season as published) for every act, and for all of them."""
    return [(None, EVERY_ACT)] + [
        (row["season"], row["season"]) for row in db.seasons(conn, QUEUE_ID)
    ]


def targets(conn):
    """Return (account as published, puuids) for the combined view and each account."""
    found = [("combined", None)]
    for account in db.all_accounts(conn):
        found.append((label(account), [account["puuid"]]))
    return found


def collect_totals(conn):
    """Return every totals row: overall and each split, combined and per account, per act.

    position keeps each split in the order the local queries give it, so the
    Worker shows it the same way without knowing which splits are trends.
    """
    rows = []
    for season, published in acts(conn):
        for name, puuids in targets(conn):
            overall = db.headline_stats(conn, puuids, QUEUE_ID, season)
            rows.append(totals_row(name, published, "overall", "", overall))

            for split in PUBLISHED_SPLITS:
                found = db.split_stats(conn, split, puuids, QUEUE_ID, season)
                for position, totals in enumerate(found):
                    value = totals["split_value"]
                    rows.append(
                        totals_row(
                            name, published, split, value, totals, position=position
                        )
                    )

            found = db.agent_map_stats(conn, puuids, QUEUE_ID, season)
            for position, totals in enumerate(found):
                rows.append(
                    totals_row(
                        name,
                        published,
                        "agent-map",
                        totals["agent"],
                        totals,
                        detail=totals["map"],
                        position=position,
                    )
                )

    return [row for row in rows if row is not None]


def collect_sides(conn):
    """Return attack and defence per account and act, from db.side_stats."""
    rows = []
    for season, published in acts(conn):
        for name, puuids in targets(conn):
            for side in db.side_stats(conn, puuids, QUEUE_ID, season):
                rows.append(
                    (name, published) + tuple(side[c] for c in SIDES_COLUMNS[2:])
                )
    return rows


def collect_weapons(conn):
    """Return each weapon's row per account and act, from db.weapon_stats."""
    rows = []
    for season, published in acts(conn):
        for name, puuids in targets(conn):
            found = db.weapon_stats(conn, puuids, QUEUE_ID, season)
            for position, weapon in enumerate(found):
                rows.append(
                    (name, published, weapon["weapon"], weapon["weapon_type"], position)
                    + tuple(weapon[c] for c in WEAPONS_COLUMNS[5:])
                )
    return rows


def collect_standings(conn):
    """Return each account's rank per act, skipping acts it played no competitive match in."""
    rows = []
    for season, published in acts(conn):
        for standing in db.standings(conn, season=season):
            if standing["current_tier_id"] is None:
                continue
            rows.append(
                (label(standing), published)
                + tuple(standing[c] for c in STANDINGS_COLUMNS[2:])
            )
    return rows


def collect_seasons(conn):
    return [tuple(row[c] for c in SEASONS_COLUMNS) for row in db.seasons(conn)]


def inserts(table, columns, rows):
    """Yield one INSERT per row."""
    names = ", ".join(columns)
    for row in rows:
        values = ", ".join(quote(value) for value in row)
        yield f"INSERT INTO {table} ({names}) VALUES ({values});"


SCHEMA_PATH = config.ROOT / "worker" / "schema.sql"


def statements(tables):
    """Yield the whole export: the schema, which drops and makes every table, then the rows.

    tables maps each table to (columns, rows). Made again rather than emptied,
    so a row that should no longer exist, such as an agent dropped by a
    corrected extractor, does not survive, and a column added to the schema
    reaches D1 with the next export.
    """
    yield SCHEMA_PATH.read_text().rstrip()
    for table, (columns, rows) in tables.items():
        yield from inserts(table, columns, rows)


DESCRIPTION = "Write the stored aggregates to worker/stats.sql for Cloudflare D1."


def main():
    """Write the export. Returns 0, or 1 if there was nothing to export."""
    conn = db.connect()
    tables = {
        "totals": (TOTALS_COLUMNS, collect_totals(conn)),
        "sides": (SIDES_COLUMNS, collect_sides(conn)),
        "weapons": (WEAPONS_COLUMNS, collect_weapons(conn)),
        "standings": (STANDINGS_COLUMNS, collect_standings(conn)),
        "seasons": (SEASONS_COLUMNS, collect_seasons(conn)),
    }

    if not tables["totals"][1]:
        print("nothing to export", file=sys.stderr)
        return 1

    lines = statements(tables)
    config.OUT_PATH.write_text("\n".join(lines) + "\n")
    counts = ", ".join(f"{len(rows)} {table}" for table, (_, rows) in tables.items())
    print(f"wrote {counts} to {config.OUT_PATH}")
    return 0
