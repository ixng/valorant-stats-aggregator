"""Rebuild every derived table from the archived raw responses.

The tables ingest.py fills are a cache of what the extractor reads out of each
match. The compressed responses in match_archives are the record: the API only
serves recent matches, so for anything older they are the only copy. When the
extractor learns to read a new field, this replays every archived match through
it into a fresh database, so the new column is filled for all of history rather
than only for matches ingested from now on.

A fresh file rather than ALTER TABLE, for two reasons. ALTER TABLE cannot add a
NOT NULL column without a default, so a migrated database would end up with a
looser schema than a new one. And replaying into an empty schema proves the
archive alone reproduces the database: every column that existed before is
compared against the old file, and nothing is replaced unless all of them
match. Makes no API calls.

    python rebuild.py            build valstats.rebuilt.db and compare it
    python rebuild.py --replace  then, if it matches, swap it into place
"""

import argparse
import datetime
import json
import sqlite3
import sys
import zlib

import config
import db
import ingest

# Every table the rebuild fills. accounts is copied, not replayed, because it
# comes from resolving names against the API rather than from a match.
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


def archived_matches(conn):
    """Yield every archived match as the parsed API response, oldest first."""
    cursor = conn.execute(
        "SELECT a.raw FROM match_archives a "
        "JOIN matches m ON m.match_id = a.match_id "
        "ORDER BY m.started_at, m.match_id"
    )
    for (raw,) in cursor:
        yield json.loads(zlib.decompress(raw))


def rebuild(source, target, maps, agents=()):
    """Fill target, an empty database, from source's archive. Returns matches replayed.

    Maps from the config go in before any match and agent roles after them,
    as ingest.main does, so the config's names and standard-map flags win over
    the API's and every stored agent the config lists has its role.
    """
    db.create_tables(target)
    db.prefill_maps(target, maps)

    # synced_through is copied too, so the first ingest after a rebuild still
    # stops early. A source from before the column has nothing to copy.
    carries_sync = "synced_through" in columns(source, "accounts")
    with target:
        for account in db.all_accounts(source):
            db.save_account(target, account["puuid"], account["name"], account["tag"])
            if carries_sync:
                synced = db.synced_through(source, account["puuid"])
                db.set_synced_through(target, account["puuid"], synced)

    replayed = 0
    for match in archived_matches(source):
        ingest.save_match(target, match)
        replayed += 1

    db.set_agent_roles(target, agents)
    db.refresh_statistics(target)
    return replayed


def columns(conn, table, schema="main"):
    """Return the column names of a table, in declaration order."""
    return [row[1] for row in conn.execute(f"PRAGMA {schema}.table_info({table})")]


def differences(target, source_path):
    """Compare every table on the columns the old database has.

    Returns a list of (table, rows only in the old file, rows only in the new).
    Columns and tables the old file lacks are the point of a rebuild, so they
    are not compared. Call it with no transaction open on target: DETACH refuses while
    one is. The archive's raw bytes are compared decompressed, since the same
    JSON can compress to different bytes.
    """
    target.execute("ATTACH DATABASE ? AS old", (str(source_path),))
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
                target.execute(
                    f"SELECT COUNT(*) FROM (SELECT {selected} FROM {a}.{table} "
                    f"EXCEPT SELECT {selected} FROM {b}.{table})"
                ).fetchone()[0]
                for a, b in (("old", "main"), ("main", "old"))
            )
            if only_old or only_new:
                found.append((table, only_old, only_new))

        old_raw = dict(target.execute("SELECT match_id, raw FROM old.match_archives"))
        new_raw = target.execute("SELECT match_id, raw FROM match_archives").fetchall()
        for match_id, raw in new_raw:
            if match_id in old_raw and json.loads(zlib.decompress(raw)) != json.loads(
                zlib.decompress(old_raw[match_id])
            ):
                found.append(("match_archives (content)", 1, 1))
                break
        return found
    finally:
        target.execute("DETACH DATABASE old")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Rebuild the database from its own archive of raw responses."
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="swap the rebuilt file into place if it matches the old one, "
        "keeping the old one beside it",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    source_path = config.DB_PATH
    target_path = source_path.with_suffix(".rebuilt.db")
    # Timestamped, so a second rebuild keeps the first one's backup too.
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_path = source_path.with_suffix(f".before-rebuild-{stamp}.db")

    if not source_path.exists():
        print(f"{source_path} does not exist", file=sys.stderr)
        return 1

    target_path.unlink(missing_ok=True)
    # Read-only, so nothing here can change the file being rebuilt from.
    source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    target = db.connect(target_path)
    try:
        replayed = rebuild(
            source,
            target,
            config.load_maps(config.MAP_PATH),
            config.load_agents(config.AGENT_PATH),
        )
        found = differences(target, source_path)
    finally:
        source.close()
        target.close()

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
        source_path.rename(backup_path)
        target_path.rename(source_path)
        print(f"replaced {source_path.name}; the old file is {backup_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
