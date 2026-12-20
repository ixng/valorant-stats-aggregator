"""Tests that the migrations build the schema the pipeline expects.

Until db.py moves onto Django's connection, two definitions of the match
tables exist: db.create_tables, which the pipeline and the other tests use, and
migration 0001, which Django runs. These tests hold them to the same schema,
column by column and key by key, so neither can drift while both exist.
"""

import re
import sqlite3

import pytest
from django.core.management import call_command
from django.db import connection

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


def describe(execute, table):
    """Return everything SQLite knows about a table's shape, as comparable values.

    execute runs one statement and returns its rows as tuples, so the same
    function reads a sqlite3 connection and Django's.
    """
    (sql,) = execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", [table]
    )[0]
    return {
        # cid, name, type, notnull, default, position in the primary key
        "columns": execute(f"PRAGMA table_info({table})"),
        # id, seq, parent table, from, to, on update, on delete, match
        "foreign_keys": sorted(execute(f"PRAGMA foreign_key_list({table})")),
        "without_rowid": bool(re.search(r"WITHOUT\s+ROWID", sql, re.IGNORECASE)),
    }


def reference_schema():
    """An in-memory database with the match tables built the way the pipeline does."""
    reference = sqlite3.connect(":memory:")
    db.create_tables(reference)
    return reference


def django_execute(sql, params=()):
    """Run one statement on Django's connection and return its rows as tuples."""
    with connection.cursor() as cursor:
        cursor.execute(sql.replace("?", "%s"), params)
        return [tuple(row) for row in cursor.fetchall()]


@pytest.mark.django_db
def test_migrations_build_the_same_tables_as_create_tables():
    reference = reference_schema()

    def reference_execute(sql, params=()):
        return [tuple(row) for row in reference.execute(sql, params)]

    for table in MATCH_TABLES:
        assert describe(django_execute, table) == describe(reference_execute, table)


def test_reference_schema_has_every_match_table():
    """The comparison above checks the tables listed, so the list must be complete.

    A table added to create_tables but not to MATCH_TABLES would otherwise
    never be compared.
    """
    names = {
        row[0]
        for row in reference_schema().execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert names == set(MATCH_TABLES)


@pytest.mark.django_db
def test_the_four_composite_foreign_keys_survive_migration():
    """The reason the tables are SQL rather than models, checked directly.

    foreign_key_list gives one row per column, so a key over two columns is two
    rows sharing an id.
    """
    composite = set()
    for table in MATCH_TABLES:
        columns_per_key = {}
        for key_id, _, parent, *_ in django_execute(
            f"PRAGMA foreign_key_list({table})"
        ):
            columns_per_key.setdefault((key_id, parent), 0)
            columns_per_key[(key_id, parent)] += 1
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
def test_foreign_keys_are_enforced_on_djangos_connection():
    """db.connect turns the pragma on by hand; Django's connection must too."""
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA foreign_keys")
        assert cursor.fetchone()[0] == 1


@pytest.mark.django_db
def test_models_and_migrations_agree():
    """A model change with no migration to match fails here, not on a server."""
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)
