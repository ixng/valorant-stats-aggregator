"""Tests for rebuilding the database from its archive of raw responses.

Each test stores a couple of matches through ingest.save_match, exactly as an
API run would, into a migrated file in pytest's tmp_path, reached as a second
database alias the way manage.py rebuild reaches its own. The rebuild then
reads only that file's archive.
"""

import contextlib
import shutil
import sqlite3

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections

import db
import ingest
import rebuild

ME = "puuid-me"
STRANGER = "puuid-stranger"
MAPS = [("map-ascent", "Ascent")]


def player(puuid, team_id, kills):
    return {
        "puuid": puuid,
        "team_id": team_id,
        "agent": {"id": "agent-jett", "name": "Jett"},
        "account_level": 200,
        "tier": {"id": 19, "name": "Diamond 2"},
        "stats": {
            "score": 4000,
            "kills": kills,
            "deaths": 15,
            "assists": 5,
            "headshots": 25,
            "bodyshots": 70,
            "legshots": 5,
            "damage": {"dealt": 3000, "received": 2600},
        },
    }


def api_match(match_id, season, kills):
    """The smallest response save_match accepts, in the API's own shape."""
    return {
        "metadata": {
            "match_id": match_id,
            "map": {"id": "map-ascent", "name": "Ascent"},
            "queue": {"id": "competitive", "name": "Competitive", "mode_type": "Std"},
            "started_at": "2026-09-01T12:00:00Z",
            "season": {"id": "season-uuid", "short": season},
        },
        "players": [player(ME, "Blue", kills), player(STRANGER, "Red", 10)],
        "teams": [
            {"team_id": "Blue", "rounds": {"won": 13, "lost": 7}, "won": True},
            {"team_id": "Red", "rounds": {"won": 7, "lost": 13}, "won": False},
        ],
        "rounds": [
            {
                "result": "Elimination",
                "winning_team": "Blue",
                "ceremony": "CeremonyDefault",
                "plant": None,
                "defuse": None,
                "stats": [
                    {
                        "player": {"puuid": puuid},
                        "stats": {
                            "score": 200,
                            "kills": int(puuid == ME),
                            "headshots": 1,
                            "bodyshots": 0,
                            "legshots": 0,
                        },
                        "damage_events": [{"player": {"puuid": target}, "damage": 150}],
                        "economy": {"loadout_value": 3900},
                        "was_afk": False,
                    }
                    for puuid, target in ((ME, STRANGER), (STRANGER, ME))
                ],
            }
        ],
        "kills": [
            {
                "round": 0,
                "time_in_round_in_ms": 900,
                "killer": {"puuid": ME},
                "victim": {"puuid": STRANGER},
                "assistants": [],
            }
        ],
    }


@pytest.fixture(scope="session")
def migrated(tmp_path_factory, django_db_setup, django_db_blocker):
    """An empty database file built by the migrations, once per test run.

    Each test copies it rather than migrating its own, which takes a third of
    a second a time.
    """
    path = tmp_path_factory.mktemp("migrated") / "empty.db"
    with django_db_blocker.unblock(), rebuild.database("migrated", path):
        call_command("migrate", database="migrated", verbosity=0)
    return path


@pytest.fixture
def blank(migrated, tmp_path, django_db_blocker):
    """Return a function that copies the migrated file to a name in tmp_path."""

    def make(name):
        path = tmp_path / name
        shutil.copyfile(migrated, path)
        return path

    with django_db_blocker.unblock():
        yield make


@pytest.fixture
def old_path(blank):
    """A database file holding two matches stored the ordinary way."""
    path = blank("old.db")
    with rebuild.database("old", path) as conn:
        db.prefill_maps(conn, MAPS)
        db.save_account(conn, ME, "me", "tag")
        ingest.save_match(conn, api_match("match-1", "e9a1", kills=12))
        ingest.save_match(conn, api_match("match-2", "e11a5", kills=30))
    return path


@contextlib.contextmanager
def rebuilt_from(old_path, blank, agents=()):
    """Rebuild old_path's archive into a fresh migrated file, and yield its connection."""
    with (
        rebuild.database("old", old_path) as source,
        rebuild.database("new", blank("new.db")) as target,
    ):
        replayed = rebuild.rebuild(source, target, MAPS, agents)
        assert replayed == 2
        yield target


@pytest.fixture
def rebuilt(old_path, blank):
    with rebuilt_from(old_path, blank) as target:
        yield target


def alter(path, *statements):
    """Change an old file behind Django's back, as an older schema would have it."""
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        for statement in statements:
            conn.execute(statement)
        conn.commit()


def test_rebuild_reproduces_every_table(rebuilt, old_path):
    assert rebuild.differences(rebuilt, old_path) == []
    # Per-appearance kills before the match count, so an empty rebuild of an
    # empty source cannot pass.
    assert db.headline_stats(rebuilt)["kills"] == 42
    assert db.headline_stats(rebuilt)["matches"] == 2
    # One kill event per match, replayed into the weapon table too.
    assert db.fetch_value(rebuilt, "SELECT SUM(kills) FROM weapon_kills") == 2


def test_rebuild_fills_a_column_the_old_file_lacked(old_path, blank):
    """The case rebuild exists for: a column added after matches were stored."""
    alter(old_path, "ALTER TABLE performances DROP COLUMN account_level")

    with rebuilt_from(old_path, blank) as target:
        levels = db.fetch_all(target, "SELECT DISTINCT account_level FROM performances")
        # The missing column is not a difference; every other column still is checked.
        assert rebuild.differences(target, old_path) == []
        assert [row["account_level"] for row in levels] == [200]
        assert db.headline_stats(target, season="e11a5")["kills"] == 30


def test_a_table_the_old_file_lacked_is_not_a_difference(rebuilt, old_path):
    """tiers did not exist before 1.2; a rebuild adding it must still be accepted."""
    alter(old_path, "DROP TABLE tiers")

    assert rebuild.differences(rebuilt, old_path) == []
    tiers = db.fetch_all(rebuilt, "SELECT name FROM tiers")
    assert [row["name"] for row in tiers] == ["Diamond 2"]


def test_a_rebuilt_database_comes_with_planner_statistics(rebuilt):
    counts = {
        row["tbl"]: row["stat"]
        for row in db.fetch_all(rebuilt, "SELECT tbl, stat FROM sqlite_stat1")
    }

    # Two matches, two players each.
    assert counts["performances"].split()[0] == "4"


def test_differences_reports_a_changed_value(rebuilt, old_path):
    """Without this, an empty result could mean the comparison never ran."""
    db.execute(
        rebuilt,
        "UPDATE performances SET kills = kills + 1 WHERE puuid = %(me)s",
        {"me": ME},
    )

    assert rebuild.differences(rebuilt, old_path) == [("performances", 2, 2)]


def test_rebuild_gives_agents_their_roles(old_path, blank):
    with rebuilt_from(old_path, blank, [("agent-jett", "Jett", "Duelist")]) as target:
        (row,) = db.split_stats(target, "role")

    assert (row["split_value"], row["kills"]) == ("Duelist", 42)


def test_rebuild_carries_each_accounts_synced_through(old_path, blank):
    """Without it, the first ingest after a rebuild sweeps every account's whole window."""
    with rebuild.database("old", old_path) as conn:
        db.set_synced_through(conn, ME, "2026-09-01T12:00:00.38Z")

    with rebuilt_from(old_path, blank) as target:
        assert db.synced_through(target, ME) == "2026-09-01T12:00:00.38Z"
        assert rebuild.differences(target, old_path) == []


# ----------------------------------------------------------------------------
# The whole file, as manage.py rebuild runs it
# ----------------------------------------------------------------------------


def test_rebuilding_a_file_keeps_djangos_tables(old_path, tmp_path):
    """The login and migration history must survive a rebuild and its swap.

    A rebuild into a freshly migrated file would lose them: the user row, and
    with it the only way into the dashboard.
    """
    with rebuild.database("old", old_path):
        get_user_model().objects.db_manager("old").create_user("ian", password="x")
    target_path = tmp_path / "old.rebuilt.db"

    replayed, found = rebuild.rebuild_file(old_path, target_path, MAPS)

    assert (replayed, found) == (2, [])
    with rebuild.database("new", target_path) as target:
        assert db.headline_stats(target)["kills"] == 42
        users = db.fetch_all(target, "SELECT username FROM users_user")
        assert [row["username"] for row in users] == ["ian"]


def test_rebuilding_a_file_replays_into_emptied_tables(old_path, tmp_path):
    """A row the archive cannot produce must not survive into the rebuilt file.

    The copy starts with every match row in it, so without emptying the tables
    first the comparison would pass whether or not the replay worked.
    """
    with rebuild.database("old", old_path) as conn:
        db.execute(conn, "DELETE FROM match_archives WHERE match_id = 'match-1'")

    replayed, found = rebuild.rebuild_file(old_path, tmp_path / "new.db", MAPS)

    assert replayed == 1
    assert ("matches", 1, 0) in found


def test_rebuilding_a_file_never_writes_to_the_old_one(old_path, tmp_path):
    before = old_path.read_bytes()

    rebuild.rebuild_file(old_path, tmp_path / "new.db", MAPS)

    assert old_path.read_bytes() == before


# ----------------------------------------------------------------------------
# Loading a file into PostgreSQL, as manage.py load_sqlite does
# ----------------------------------------------------------------------------


@pytest.fixture
def second_database(monkeypatch):
    """Let a test that uses conn open an SQLite file beside it.

    Django refuses a listed database a test did not declare, and these exist
    only while the command runs. It checks on connecting, and lets an unlisted
    one through, so each is taken off the list for that moment.
    """
    real = rebuild.database

    @contextlib.contextmanager
    def connected(alias, name):
        with real(alias, name) as connection:
            settings = connections.settings.pop(alias)
            connection.ensure_connection()
            connections.settings[alias] = settings
            yield connection

    monkeypatch.setattr(rebuild, "database", connected)


def test_a_file_loads_into_postgresql(old_path, conn, second_database, capsys):
    before = old_path.read_bytes()

    call_command("load_sqlite", str(old_path))

    assert "loaded 2 matches from old.db" in capsys.readouterr().out
    assert db.headline_stats(conn)["kills"] == 42
    assert db.headline_stats(conn)["matches"] == 2
    # The raw responses come too, or nothing could be rebuilt from here later.
    assert len(list(rebuild.archived_matches(conn))) == 2
    assert old_path.read_bytes() == before


def test_a_second_load_is_refused(old_path, conn, second_database):
    call_command("load_sqlite", str(old_path))

    with pytest.raises(CommandError, match="already holds 2 matches"):
        call_command("load_sqlite", str(old_path))

    assert db.headline_stats(conn)["matches"] == 2


def test_a_load_that_fails_partway_leaves_nothing(
    old_path, conn, second_database, monkeypatch
):
    """Half a load would be refused by the next run, and be hard to notice."""
    save = ingest.save_match

    def fail_on_the_second(target, match):
        if match["metadata"]["match_id"] == "match-2":
            raise RuntimeError("stopped")
        save(target, match)

    monkeypatch.setattr(ingest, "save_match", fail_on_the_second)

    with pytest.raises(RuntimeError, match="stopped"):
        call_command("load_sqlite", str(old_path))

    assert db.fetch_value(conn, "SELECT COUNT(*) FROM matches") == 0


def test_a_missing_file_is_refused_by_name(conn, tmp_path):
    with pytest.raises(CommandError, match=r"typo\.db is not a file"):
        call_command("load_sqlite", str(tmp_path / "typo.db"))


def test_a_load_into_sqlite_is_refused(old_path, conn, monkeypatch):
    monkeypatch.setattr(conn, "vendor", "sqlite")

    with pytest.raises(CommandError, match="this one is sqlite"):
        call_command("load_sqlite", str(old_path))
