"""Rebuild every derived table from the archived raw responses.

The tables ingest fills are a cache of what the extractor reads out of each
match. The compressed responses in match_archives are the record: the API only
serves recent matches, so for anything older they are the only copy. When the
extractor learns to read a new field, this replays every archived match through
it, so the new column is filled for all of history rather than only for
matches ingested from now on.

How, in order, inside one transaction:

1. Lock the match tables against writes, so an ingest waits its turn.
2. Copy them into a schema of their own, before_rebuild.
3. Empty them, then migrate. Emptied first, because PostgreSQL refuses to add
   a NOT NULL column with no default to a table that has rows.
4. Replay the archive from the copy into the emptied tables.
5. Compare every column the copy has with the rebuilt one. New columns are the
   point of a rebuild and are not compared, nor are any named by --expect.
6. With --replace, and only if nothing else differs, commit. Otherwise roll
   back, which undoes the migration too.

Pages keep reading the old figures until the commit. The exception is a table
a migration alters: that locks it, so a page reading it waits for the end.

replay() is told which schema to read from and which to write to. Here it
writes to the live tables. A site too busy to hold that lock would have it
fill a second schema while the live one is still read and written, then swap
the two.

Makes no API calls.

    python manage.py rebuild            rebuild, compare, and undo it all
    python manage.py rebuild --replace  keep the result if it matches
    python manage.py rebuild --replace --expect performances.kills
                                        allow that column to change
"""

import argparse
import contextlib
import json
import sys
import zlib

from django.core.management import call_command
from django.db import transaction

import config
import db
import ingest

LIVE = "public"
OLD = "before_rebuild"

ARCHIVE = "match_archives"

# Every table an archived match fills, parents before children, which is also
# the order save_match writes them in. accounts is not here: it comes from
# resolving names against the API, so a rebuild leaves it alone.
TABLES = (
    "maps",
    "queues",
    "agents",
    "tiers",
    "matches",
    ARCHIVE,
    "teams",
    "performances",
    "rounds",
    "round_performances",
    "weapon_kills",
)

DESCRIPTION = "Rebuild the match tables from the archive of raw responses."


# ----------------------------------------------------------------------------
# Replaying the archive
# ----------------------------------------------------------------------------


@contextlib.contextmanager
def tables_in(conn, schema):
    """Point unqualified table names at schema for the length of the block.

    The writes in db.py name no schema, so this decides where they land. The
    setting lasts for the transaction, which this opens so that it can never
    be ignored; if the block fails, the rollback puts the old one back.
    """
    use = "SELECT set_config('search_path', %(path)s, true)"
    with db.atomic(conn):
        before = db.fetch_value(conn, "SELECT current_setting('search_path')")
        db.execute(conn, use, {"path": schema})
        yield
        db.execute(conn, use, {"path": before})


def archived_matches(conn, schema=LIVE):
    """Yield every archived match in schema as the parsed response, oldest first.

    Needs a transaction. The cursor stays on the server and sends a batch at a
    time, so the whole archive is never in memory at once.
    """
    with conn.chunked_cursor() as cursor:
        cursor.execute(
            f"SELECT a.raw FROM {schema}.{ARCHIVE} a "
            f"JOIN {schema}.matches m ON m.match_id = a.match_id "
            "ORDER BY m.started_at, m.match_id"
        )
        for (raw,) in cursor:
            yield json.loads(zlib.decompress(raw))


def replay(conn, source, target, maps, agents=()):
    """Fill the tables in schema target from the archive in schema source.

    The target's tables must exist and be empty. Returns the number of matches
    replayed. Maps from the config go in before any match and agent roles
    after them, as ingest does, so the config's names and standard-map flags
    win over the API's and every stored agent the config lists has its role.
    """
    replayed = 0
    with tables_in(conn, target):
        db.prefill_maps(conn, maps)
        for match in archived_matches(conn, source):
            ingest.save_match(conn, match)
            replayed += 1
        db.set_agent_roles(conn, agents)
    return replayed


# ----------------------------------------------------------------------------
# Comparing with what was there before
# ----------------------------------------------------------------------------


def columns(conn, schema, table):
    """Return a table's column names in declaration order, or [] if it does not exist."""
    rows = db.fetch_all(
        conn,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = %(schema)s AND table_name = %(table)s "
        "ORDER BY ordinal_position",
        {"schema": schema, "table": table},
    )
    return [row["column_name"] for row in rows]


def unmatched(conn, table, names):
    """Return (rows only in the old table, rows only in the rebuilt one), on these columns."""
    selected = ", ".join(names)
    return tuple(
        db.fetch_value(
            conn,
            f"SELECT COUNT(*) FROM (SELECT {selected} FROM {a}.{table} "
            f"EXCEPT SELECT {selected} FROM {b}.{table}) AS missing",
        )
        for a, b in ((OLD, LIVE), (LIVE, OLD))
    )


def altered_responses(conn):
    """Return how many archived responses no longer say what they did.

    Compared parsed, since the same JSON can compress to different bytes, but
    only where the bytes differ, which is quicker by far.
    """
    rows = db.fetch_all(
        conn,
        f"SELECT o.raw AS old, n.raw AS new FROM {OLD}.{ARCHIVE} o "
        f"JOIN {LIVE}.{ARCHIVE} n ON n.match_id = o.match_id WHERE o.raw <> n.raw",
    )
    return sum(
        json.loads(zlib.decompress(row["old"]))
        != json.loads(zlib.decompress(row["new"]))
        for row in rows
    )


def differences(conn, expected=()):
    """Compare every rebuilt table with its copy, on the columns the copy has.

    expected holds (table, column) pairs allowed to change. Returns two lists:
    the differences that should not be there, as (table, rows only in the old
    one, rows only in the new), and the expected changes, as (table, rows).
    """
    found = []
    changed = []
    for table in TABLES:
        rebuilt = columns(conn, LIVE, table)
        shared = [name for name in columns(conn, OLD, table) if name in rebuilt]
        if not shared:
            continue
        if table == ARCHIVE:
            shared = ["match_id"]
        fixed = [name for name in shared if (table, name) not in expected]
        counts = unmatched(conn, table, fixed) if fixed else (0, 0)
        if any(counts):
            found.append((table, *counts))
        elif len(fixed) < len(shared):
            changed.append((table, unmatched(conn, table, shared)[0]))

    altered = altered_responses(conn)
    if altered:
        found.append((f"{ARCHIVE} (content)", altered, altered))
    return found, changed


# ----------------------------------------------------------------------------
# The rebuild
# ----------------------------------------------------------------------------


def rebuild(conn, maps, agents=(), expected=()):
    """Steps 1 to 5 of the module docstring. The caller commits or rolls back.

    Returns (matches replayed, differences, expected changes).
    """
    # A table a waiting migration has yet to create has nothing to copy.
    existing = [table for table in TABLES if columns(conn, LIVE, table)]
    # One statement, in the order save_match writes, so an ingest partway
    # through a match finishes it first instead of deadlocking with this.
    names = ", ".join(f"{LIVE}.{table}" for table in existing)
    db.execute(conn, f"LOCK TABLE {names} IN SHARE ROW EXCLUSIVE MODE")

    db.execute(conn, f"CREATE SCHEMA {OLD}")
    for table in existing:
        db.execute(conn, f"CREATE TABLE {OLD}.{table} AS SELECT * FROM {LIVE}.{table}")
    # DELETE and not TRUNCATE, which would keep readers out until the end.
    for table in reversed(existing):
        db.execute(conn, f"DELETE FROM {LIVE}.{table}")

    call_command("migrate", verbosity=0)
    replayed = replay(conn, OLD, LIVE, maps, agents)
    found, changed = differences(conn, expected)
    db.execute(conn, f"DROP SCHEMA {OLD} CASCADE")
    return replayed, found, changed


def match_column(text):
    """argparse type for --expect: "table.column", as a (table, column) pair."""
    table, _, column = text.partition(".")
    if table not in TABLES or not column:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a match table's column, such as performances.kills"
        )
    if table == ARCHIVE:
        raise argparse.ArgumentTypeError("the archive itself must never change")
    return table, column


def add_arguments(parser):
    """Add rebuild's options to parser, for manage.py rebuild and for parse_args."""
    parser.add_argument(
        "--replace",
        action="store_true",
        help="keep the rebuilt tables if they match the old ones; without it, "
        "everything is undone after the comparison",
    )
    parser.add_argument(
        "--expect",
        action="append",
        default=[],
        type=match_column,
        metavar="TABLE.COLUMN",
        help="a column whose figures are meant to change, such as "
        "performances.kills; repeat it for more than one",
    )


def parse_args(argv=None):
    """Read a command line. Returns the parsed arguments."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    add_arguments(parser)
    return parser.parse_args(argv)


def main(argv=None):
    """Parse argv and run. Returns the exit status run returns."""
    return run(parse_args(argv))


def run(args):
    """Rebuild the match tables, and with --replace keep the result.

    Returns 0, or 1 if --expect names a column that does not exist or the
    rebuild does not reproduce the old tables. Anything but a kept result
    leaves the database exactly as it was.
    """
    conn = db.connect()
    for table, column in args.expect:
        if column not in columns(conn, LIVE, table):
            print(f"{table} has no column {column}", file=sys.stderr)
            return 1

    with db.atomic(conn):
        replayed, found, changed = rebuild(
            conn,
            config.load_maps(config.MAP_PATH),
            config.load_agents(config.AGENT_PATH),
            args.expect,
        )
        kept = args.replace and not found
        if not kept:
            transaction.set_rollback(True, using=conn.alias)

    print(f"replayed {replayed} archived matches")
    for table, rows in changed:
        names = ", ".join(column for name, column in args.expect if name == table)
        print(f"  {table}: {rows} rows changed in {names}, as expected")
    if found:
        for table, only_old, only_new in found:
            print(
                f"  {table}: {only_old} rows only in the old table, "
                f"{only_new} only in the rebuilt one",
                file=sys.stderr,
            )
        print("undone: the rebuild does not reproduce the old tables", file=sys.stderr)
        return 1

    print("every other column matches" if changed else "every existing column matches")
    print("kept the rebuilt tables" if kept else "undone; add --replace to keep it")
    return 0
