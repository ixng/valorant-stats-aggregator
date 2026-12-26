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
    stored = set(db.connect().introspection.table_names())

    assert set(MATCH_TABLES) <= stored


@pytest.mark.django_db
def test_the_four_composite_foreign_keys_survive_migration():
    """The reason the tables are SQL rather than models, checked directly.

    pg_constraint has one row per key, and conkey lists the key's columns.
    """
    conn = db.connect()
    composite = {
        (row["child"], row["parent"])
        for row in db.fetch_all(
            conn,
            "SELECT conrelid::regclass::text AS child, "
            "confrelid::regclass::text AS parent "
            "FROM pg_constraint "
            "WHERE contype = 'f' AND array_length(conkey, 1) = 2",
        )
    }

    assert composite == {
        ("performances", "teams"),
        ("round_performances", "rounds"),
        ("round_performances", "performances"),
        ("weapon_kills", "performances"),
    }


@pytest.mark.django_db
def test_models_and_migrations_agree():
    """A model change with no migration to match fails here, not on a server."""
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)
