"""Rebuild every derived table from the archived raw responses.

The tables ingest fills are a cache of what the extractor reads out of each
match. The compressed responses in match_archives are the record: the API only
serves recent matches, so for anything older they are the only copy. When the
extractor learns to read a new field, this replays every archived match through
it, so the new column is filled for all of history rather than only for
matches ingested from now on.

How, in order:

1. Copy the database to valstats.rebuilt.db. The copy keeps Django's own
   tables, so the login and the migration history survive the swap.
2. Migrate the copy. A migration adding a column runs here, on the copy, and
   never on the database being rebuilt from.
3. Empty the match tables and replay the archive into them. Replaying into
   empty tables proves the archive alone reproduces the database.
4. Compare every column the old file has against the rebuilt one. Columns the
   old file lacks are the point of a rebuild and are not compared.
5. With --replace, and only if nothing differs, swap the copy into place and
   keep the old file beside it.

Makes no API calls. SQLite only for now: it copies and swaps files, and the
load into PostgreSQL in 2.6 reuses rebuild() rather than this command.

    python manage.py rebuild            build valstats.rebuilt.db and compare it
    python manage.py rebuild --replace  then, if it matches, swap it into place
"""

import argparse
import contextlib
import datetime
import json
import pathlib
import sqlite3
import sys
import zlib

from django.core.management import call_command
from django.db import connections

import config
import db
import ingest

# Every match table, parents before children. accounts is copied, not
# replayed, because it comes from resolving names against the API rather than
# from a match.
TABLES = (
    "accounts",
    "maps",
    "queues",
    "agents",
    "tiers",
    "matches",
    "match_archives",
    "teams",
    "performances",
    "rounds",
    "round_performances",
    "weapon_kills",
)

DESCRIPTION = "Rebuild the database from its own archive of raw responses."


@contextlib.contextmanager
def database(alias, name):
    """Make a second database available as alias for the length of the block.

    name is a file path, or an SQLite URI such as file:...?mode=ro. The engine
    is always SQLite; every other setting is the default database's. Yields the
    connection, and closes and forgets it afterwards.
    """
    connections.settings[alias] = {
        **connections.settings["default"],
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(name),
    }
    try:
        yield db.connect(alias)
    finally:
        connections[alias].close()
        del connections[alias]
        del connections.settings[alias]


def archived_matches(conn):
    """Yield every archived match as the parsed API response, oldest first."""
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT a.raw FROM match_archives a "
            "JOIN matches m ON m.match_id = a.match_id "
            "ORDER BY m.started_at, m.match_id"
        )
        for (raw,) in cursor:
            yield json.loads(zlib.decompress(raw))


def clear(conn):
    """Delete every row of the match tables, children first, leaving Django's alone."""
    with db.atomic(conn):
        for table in reversed(TABLES):
            db.execute(conn, f"DELETE FROM {table}")


def rebuild(source, target, maps, agents=()):
    """Fill target from source's archive. Returns the number of matches replayed.

    target must be migrated, with its match tables empty. Maps from the config
    go in before any match and agent roles after them, as ingest does, so the
    config's names and standard-map flags win over the API's and every stored
    agent the config lists has its role. synced_through is copied with each
    account, so the first ingest after a rebuild still stops early.
    """
    db.prefill_maps(target, maps)
    with db.atomic(target):
        for account in db.all_accounts(source):
            puuid = account["puuid"]
            db.save_account(target, puuid, account["name"], account["tag"])
            db.set_synced_through(target, puuid, db.synced_through(source, puuid))

    replayed = 0
    for match in archived_matches(source):
        ingest.save_match(target, match)
        replayed += 1

    db.set_agent_roles(target, agents)
    db.refresh_statistics(target)
    return replayed


def columns(conn, table, schema="main"):
    """Return the column names of a table, in declaration order."""
    return [
        row["name"]
        for row in db.fetch_all(conn, f"PRAGMA {schema}.table_info({table})")
    ]


def differences(target, source_path):
    """Compare every table on the columns the old database has.

    Returns a list of (table, rows only in the old file, rows only in the new).
    Columns and tables the old file lacks are the point of a rebuild, so they
    are not compared. Call it with no transaction open on target: DETACH
    refuses while one is. The archive's raw bytes are compared decompressed,
    since the same JSON can compress to different bytes.
    """
    db.execute(target, "ATTACH DATABASE %(path)s AS old", {"path": str(source_path)})
    try:
        found = []
        for table in TABLES:
            shared = [
                c for c in columns(target, table, "old") if c in columns(target, table)
            ]
            if not shared:
                continue
            if table == "match_archives":
                shared = ["match_id"]
            selected = ", ".join(shared)
            only_old, only_new = (
                db.fetch_value(
                    target,
                    f"SELECT COUNT(*) FROM (SELECT {selected} FROM {a}.{table} "
                    f"EXCEPT SELECT {selected} FROM {b}.{table})",
                )
                for a, b in (("old", "main"), ("main", "old"))
            )
            if only_old or only_new:
                found.append((table, only_old, only_new))

        old_raw = {
            row["match_id"]: row["raw"]
            for row in db.fetch_all(
                target, "SELECT match_id, raw FROM old.match_archives"
            )
        }
        new_raw = db.fetch_all(target, "SELECT match_id, raw FROM match_archives")
        for row in new_raw:
            old = old_raw.get(row["match_id"])
            if old is not None and json.loads(
                zlib.decompress(row["raw"])
            ) != json.loads(zlib.decompress(old)):
                found.append(("match_archives (content)", 1, 1))
                break
        return found
    finally:
        db.execute(target, "DETACH DATABASE old")


def rebuild_file(source_path, target_path, maps, agents=()):
    """Steps 1 to 4 of the module docstring. Returns (matches replayed, differences).

    target_path is overwritten. source_path is only ever opened read-only.
    """
    target_path.unlink(missing_ok=True)
    source_uri = f"file:{source_path}?mode=ro"
    with (
        contextlib.closing(sqlite3.connect(source_uri, uri=True)) as original,
        contextlib.closing(sqlite3.connect(target_path)) as copy,
    ):
        original.backup(copy)

    with (
        database("rebuild_source", source_uri) as source,
        database("rebuild_target", target_path) as target,
    ):
        call_command("migrate", database="rebuild_target", verbosity=0)
        clear(target)
        replayed = rebuild(source, target, maps, agents)
        found = differences(target, source_path)
        # The emptied rows leave free pages behind; VACUUM gives back a file
        # as compact as one built from nothing.
        db.execute(target, "VACUUM")
    return replayed, found


def add_arguments(parser):
    """Add rebuild's options to parser, for manage.py rebuild and for parse_args."""
    parser.add_argument(
        "--replace",
        action="store_true",
        help="swap the rebuilt file into place if it matches the old one, "
        "keeping the old one beside it",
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
    """Rebuild the default database's file, and with --replace swap it in.

    Returns 0, or 1 if the database is not an SQLite file, the rebuild does
    not reproduce it, or the backup name is taken.
    """
    default = db.connect()
    if default.vendor != "sqlite":
        print(
            f"rebuild copies and swaps SQLite files; the database is {default.vendor}",
            file=sys.stderr,
        )
        return 1
    source_path = pathlib.Path(default.settings_dict["NAME"])
    target_path = source_path.with_suffix(".rebuilt.db")
    # Timestamped, so a second rebuild keeps the first one's backup too.
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_path = source_path.with_suffix(f".before-rebuild-{stamp}.db")

    if not source_path.exists():
        print(f"{source_path} does not exist", file=sys.stderr)
        return 1

    replayed, found = rebuild_file(
        source_path,
        target_path,
        config.load_maps(config.MAP_PATH),
        config.load_agents(config.AGENT_PATH),
    )

    print(f"replayed {replayed} archived matches into {target_path.name}")
    if found:
        for table, only_old, only_new in found:
            print(
                f"  {table}: {only_old} rows only in the old file, "
                f"{only_new} only in the rebuilt one",
                file=sys.stderr,
            )
        print(
            "not replaced: the rebuild does not reproduce the old file", file=sys.stderr
        )
        return 1

    print("every existing column matches the old file")
    if args.replace:
        if backup_path.exists():
            print(f"not replaced: {backup_path.name} already exists", file=sys.stderr)
            return 1
        # Nothing may hold the old file open while it is renamed.
        connections.close_all()
        source_path.rename(backup_path)
        target_path.rename(source_path)
        print(f"replaced {source_path.name}; the old file is {backup_path.name}")
    return 0
