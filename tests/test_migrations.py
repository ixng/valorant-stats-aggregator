"""Tests that the migrations build the schema the pipeline expects.

Migration 0001 is the only definition of the match tables. Every other test
runs against the database it builds, so a wrong column fails those; these
check what they would not notice.
"""

import pytest
from django.core.management import call_command

import db

MATCH_TABLES = (
    "accounts",
    "agents",
    "maps",
    "match_archives",
    "matches",
    "performances",
    "queues",
    "teams",
    "tiers",
    "rounds",
    "round_performances",
    "weapon_kills",
)


@pytest.mark.django_db
def test_the_migrations_create_every_match_table():
    conn = db.connect()
    stored = {
        row["name"]
        for row in db.fetch_all(
            conn, "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }

    assert set(MATCH_TABLES) <= stored


@pytest.mark.django_db
def test_the_four_composite_foreign_keys_survive_migration():
    """The reason the tables are SQL rather than models, checked directly.

    foreign_key_list gives one row per column, so a key over two columns is two
    rows sharing an id.
    """
    conn = db.connect()
    composite = set()
    for table in MATCH_TABLES:
        columns_per_key = {}
        for key in db.fetch_all(conn, f"PRAGMA foreign_key_list({table})"):
            columns_per_key.setdefault((key["id"], key["table"]), 0)
            columns_per_key[(key["id"], key["table"])] += 1
        composite |= {
            (table, parent)
            for (_, parent), columns in columns_per_key.items()
            if columns == 2
        }

    assert composite == {
        ("performances", "teams"),
        ("round_performances", "rounds"),
        ("round_performances", "performances"),
        ("weapon_kills", "performances"),
    }


@pytest.mark.django_db
def test_the_large_tables_are_without_rowid():
    """WITHOUT ROWID halves round_performances on the real data; losing it would not fail a query."""
    conn = db.connect()
    rowless = {
        row["name"]
        for row in db.fetch_all(
            conn,
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND sql LIKE '%WITHOUT ROWID%'",
        )
    }

    assert rowless == {"rounds", "round_performances", "weapon_kills"}


@pytest.mark.django_db
def test_models_and_migrations_agree():
    """A model change with no migration to match fails here, not on a server."""
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)
