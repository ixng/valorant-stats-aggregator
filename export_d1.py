"""Write the stored aggregates out as SQL for Cloudflare D1.

Reads the local database through the same functions report.py uses, and writes
SQL to worker/stats.sql. Makes no network calls: pushing the file is a separate
step, so a bad export never reaches the published API.

Only the tracked accounts' own aggregates are written. No per-match rows and no
raw responses leave the machine.

Three tables, all replaced whole on every export:

    totals     raw sums per account, act and split, every act as season ''
    standings  rank, peak rank and level per account and act; not sums, so
               kept out of totals, as standings() is kept out of headline_stats
    seasons    the acts with competitive matches, so the Worker can find the
               latest without sorting act codes, which do not sort as text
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
    "matches",
    "wins",
    "kills",
    "deaths",
    "assists",
    "score",
    "damage",
    "damage_received",
    "headshots",
    "bodyshots",
    "legshots",
    "first_bloods",
    "rounds",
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
# split, such as the month and act trends, is not published until the Worker
# has a route for it.
PUBLISHED_SPLITS = ("agent", "map", "role")

# Where the sums start in TOTALS_COLUMNS, after the four key columns.
KEY_COLUMNS = 4


def quote(value):
    """Return value as a SQL literal. Doubles single quotes in text."""
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def label(account):
    return f"{account['name']}#{account['tag']}"


def totals_row(account, season, split_kind, split_value, totals):
    """Return one row of values in TOTALS_COLUMNS order, or None if there is no data."""
    if not totals["matches"]:
        return None
    head = (account, season, split_kind, split_value)
    return head + tuple(totals[c] for c in TOTALS_COLUMNS[KEY_COLUMNS:])


def acts(conn):
    """Return (season filter, season as published) for every act, and for all of them."""
    return [(None, EVERY_ACT)] + [
        (row["season"], row["season"]) for row in db.seasons(conn, QUEUE_ID)
    ]


def collect_totals(conn):
    """Return every totals row: overall and both splits, combined and per account, per act."""
    targets = [("combined", None)]
    for account in db.all_accounts(conn):
        targets.append((label(account), [account["puuid"]]))

    rows = []
    for season, published in acts(conn):
        for name, puuids in targets:
            overall = db.headline_stats(conn, puuids, QUEUE_ID, season)
            rows.append(totals_row(name, published, "overall", "", overall))

            for split in PUBLISHED_SPLITS:
                for totals in db.split_stats(conn, split, puuids, QUEUE_ID, season):
                    value = totals["split_value"]
                    rows.append(totals_row(name, published, split, value, totals))

    return [row for row in rows if row is not None]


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


def statements(totals, standings, seasons):
    """Yield the whole export: empty each table, then fill it.

    Emptied rather than upserted, so a row that should no longer exist, such as
    an agent dropped by a corrected extractor, does not survive every export.
    """
    for table in ("totals", "standings", "seasons"):
        yield f"DELETE FROM {table};"
    yield from inserts("totals", TOTALS_COLUMNS, totals)
    yield from inserts("standings", STANDINGS_COLUMNS, standings)
    yield from inserts("seasons", SEASONS_COLUMNS, seasons)


def main(argv=None):
    conn = db.connect(config.DB_PATH)
    try:
        totals = collect_totals(conn)
        standings = collect_standings(conn)
        seasons = collect_seasons(conn)
    finally:
        conn.close()

    if not totals:
        print("nothing to export", file=sys.stderr)
        return 1

    lines = statements(totals, standings, seasons)
    config.OUT_PATH.write_text("\n".join(lines) + "\n")
    print(
        f"wrote {len(totals)} totals, {len(standings)} standings and "
        f"{len(seasons)} acts to {config.OUT_PATH}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
