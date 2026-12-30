"""Tests for rebuilding the match tables from the archive of raw responses.

Each test stores a couple of matches through ingest.save_match, exactly as an
API run would, and rebuilds them through manage.py rebuild. The test's own
transaction encloses the rebuild's, so a rollback here is to a savepoint.
"""

import shutil

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

import config
import db
import ingest
import rebuild

pytestmark = pytest.mark.django_db

ME = "puuid-me"
STRANGER = "puuid-stranger"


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


@pytest.fixture
def stored():
    """A database holding two matches stored the ordinary way."""
    conn = db.connect()
    db.prefill_maps(conn, config.load_maps(config.MAP_PATH))
    db.save_account(conn, ME, "me", "tag")
    ingest.save_match(conn, api_match("match-1", "e9a1", kills=12))
    ingest.save_match(conn, api_match("match-2", "e11a5", kills=30))
    return conn


def total_kills(conn):
    return db.fetch_value(conn, "SELECT SUM(kills) FROM performances")


def alter_stored_kills(conn):
    """Make the stored kills of both ME rows disagree with the archive."""
    db.execute(
        conn,
        "UPDATE performances SET kills = kills + 1 WHERE puuid = %(me)s",
        {"me": ME},
    )


# ----------------------------------------------------------------------------
# Keeping, undoing and refusing
# ----------------------------------------------------------------------------


def test_a_rebuild_reproduces_what_was_stored(stored, capsys):
    call_command("rebuild", "--replace")

    out = capsys.readouterr().out
    assert "replayed 2 archived matches" in out
    assert "kept the rebuilt tables" in out
    # Kills before the match count, so an empty rebuild cannot pass.
    assert db.headline_stats(stored)["kills"] == 42
    assert db.headline_stats(stored)["matches"] == 2
    assert db.fetch_value(stored, "SELECT SUM(kills) FROM weapon_kills") == 2


def test_the_rows_really_are_replayed(stored, monkeypatch, capsys):
    """A rebuild that left the old rows in place would match them every time."""
    monkeypatch.setattr(rebuild, "archived_matches", lambda conn, schema: iter([]))

    with pytest.raises(SystemExit):
        call_command("rebuild", "--replace")

    assert "performances: 4 rows only in the old table, 0" in capsys.readouterr().err
    assert db.headline_stats(stored)["matches"] == 2


def test_a_difference_is_refused_and_undone(stored, capsys):
    alter_stored_kills(stored)

    with pytest.raises(SystemExit) as exit:
        call_command("rebuild", "--replace")

    assert exit.value.code == 1
    err = capsys.readouterr().err
    assert "performances: 2 rows only in the old table, 2 only in the rebuilt" in err
    assert "undone" in err
    # Still the altered figures: 13 and 31 for ME, 10 twice for STRANGER.
    assert total_kills(stored) == 64


def test_without_replace_nothing_is_kept(stored, monkeypatch, capsys):
    agents = [("agent-jett", "Jett", "Duelist")]
    monkeypatch.setattr(config, "load_agents", lambda path: agents)

    call_command("rebuild", "--expect", "agents.role")

    out = capsys.readouterr().out
    assert "agents: 1 rows changed in role, as expected" in out
    assert "undone; add --replace" in out
    assert db.fetch_value(stored, "SELECT role FROM agents") is None


def test_the_copy_is_gone_afterwards(stored):
    call_command("rebuild", "--replace")

    assert rebuild.columns(stored, rebuild.OLD, "matches") == []


def test_what_the_archive_does_not_hold_is_left_alone(stored):
    """Sync points, logins and the run history are not match data."""
    db.set_synced_through(stored, ME, "2026-09-01T12:00:00.38Z")
    db.start_ingest_run(stored, "2026-12-20T09:00:00.000000Z", "sweep")
    get_user_model().objects.create_user("ian", password="x")

    call_command("rebuild", "--replace")

    assert db.synced_through(stored, ME) == "2026-09-01T12:00:00.38Z"
    assert len(db.ingest_runs(stored)) == 1
    assert get_user_model().objects.get().username == "ian"


def test_a_match_with_no_archived_response_stops_it(stored, capsys):
    """Replaying would lose that match for good."""
    db.execute(stored, "DELETE FROM match_archives WHERE match_id = 'match-1'")

    with pytest.raises(SystemExit):
        call_command("rebuild", "--replace")

    assert "matches: 1 rows only in the old table" in capsys.readouterr().err
    assert db.headline_stats(stored)["matches"] == 2


def test_an_altered_response_stops_it(stored, monkeypatch, capsys):
    """The archive is the only copy, so a rebuild must never rewrite it."""
    archive_row = ingest.archive_row

    def altered(match):
        return archive_row({**match, "extra": True})

    monkeypatch.setattr(ingest, "archive_row", altered)

    with pytest.raises(SystemExit):
        call_command("rebuild", "--replace")

    assert "match_archives (content): 2 rows" in capsys.readouterr().err


# ----------------------------------------------------------------------------
# Changing a figure on purpose
# ----------------------------------------------------------------------------


def test_an_expected_change_is_kept(stored, capsys):
    alter_stored_kills(stored)

    call_command("rebuild", "--replace", "--expect", "performances.kills")

    out = capsys.readouterr().out
    assert "performances: 2 rows changed in kills, as expected" in out
    assert total_kills(stored) == 62


def test_an_expected_change_does_not_excuse_another(stored, capsys):
    alter_stored_kills(stored)
    db.execute(stored, "UPDATE performances SET deaths = deaths + 1")

    with pytest.raises(SystemExit):
        call_command("rebuild", "--replace", "--expect", "performances.kills")

    assert "undone" in capsys.readouterr().err
    assert total_kills(stored) == 64


@pytest.mark.parametrize(
    "column", ["performances", "accounts.name", "match_archives.raw"]
)
def test_only_a_match_tables_column_can_be_expected(stored, column):
    with pytest.raises(CommandError):
        call_command("rebuild", "--expect", column)


def test_a_misspelt_column_is_refused_before_anything_runs(stored, capsys):
    with pytest.raises(SystemExit):
        call_command("rebuild", "--expect", "performances.kill")

    captured = capsys.readouterr()
    assert "performances has no column kill" in captured.err
    assert captured.out == ""


# ----------------------------------------------------------------------------
# A new column, the case rebuild exists for
# ----------------------------------------------------------------------------


@pytest.fixture
def waiting_migration(stored, tmp_path, monkeypatch, settings):
    """Return a function that adds migration 0003, holding the given SQL.

    The matches migrations are copied to a package of their own with the new
    one beside them, so nothing is written to the repository.
    """

    def add(sql):
        # A name per test: Python keeps an imported package until it exits.
        package = tmp_path / f"later_{tmp_path.name}"
        shutil.copytree(config.ROOT / "matches" / "migrations", package)
        (package / "0003_later.py").write_text(
            "from django.db import migrations\n\n\n"
            "class Migration(migrations.Migration):\n"
            '    dependencies = [("matches", "0002_ingest_runs")]\n'
            f"    operations = [migrations.RunSQL({sql!r})]\n"
        )
        monkeypatch.syspath_prepend(tmp_path)
        settings.MIGRATION_MODULES = {"matches": package.name}

    return add


def applied(conn):
    return db.fetch_value(
        conn, "SELECT COUNT(*) FROM django_migrations WHERE name = '0003_later'"
    )


# NOT NULL with no default, which only an empty table accepts.
ADD_LEVEL = "ALTER TABLE performances ADD COLUMN account_level INTEGER NOT NULL"


def test_a_new_column_is_filled_for_every_old_match(stored, waiting_migration):
    db.execute(stored, "ALTER TABLE performances DROP COLUMN account_level")
    waiting_migration(ADD_LEVEL)

    call_command("rebuild", "--replace")

    levels = db.fetch_all(stored, "SELECT account_level FROM performances")
    assert [row["account_level"] for row in levels] == [200] * 4
    assert applied(stored) == 1


def test_undoing_takes_the_migration_back_too(stored, waiting_migration):
    """Left applied, the column would exist with nothing to fill it."""
    db.execute(stored, "ALTER TABLE performances DROP COLUMN account_level")
    waiting_migration(ADD_LEVEL)

    call_command("rebuild")

    assert "account_level" not in rebuild.columns(stored, "public", "performances")
    assert applied(stored) == 0
    assert total_kills(stored) == 62


def test_a_table_that_did_not_exist_is_filled(stored, waiting_migration):
    db.execute(stored, "DROP TABLE weapon_kills")
    create = (
        "CREATE TABLE weapon_kills (match_id TEXT NOT NULL, puuid TEXT NOT NULL, "
        "weapon TEXT NOT NULL, weapon_type TEXT NOT NULL, kills INTEGER NOT NULL, "
        "PRIMARY KEY (match_id, puuid, weapon))"
    )
    waiting_migration(create)

    call_command("rebuild", "--replace")

    assert db.fetch_value(stored, "SELECT SUM(kills) FROM weapon_kills") == 2


# ----------------------------------------------------------------------------
# Replaying into another set of tables
# ----------------------------------------------------------------------------


def test_replay_fills_whichever_schema_it_is_given(stored):
    """What a rebuild beside the live tables would need, without touching them."""
    db.execute(stored, "CREATE SCHEMA beside")
    for table in rebuild.TABLES:
        db.execute(
            stored,
            f"CREATE TABLE beside.{table} (LIKE public.{table} INCLUDING ALL)",
        )
    alter_stored_kills(stored)

    replayed = rebuild.replay(stored, "public", "beside", [])

    assert replayed == 2
    # From the archive, so without the alteration made to the live rows.
    assert db.fetch_value(stored, "SELECT SUM(kills) FROM beside.performances") == 62
    assert total_kills(stored) == 64
    # Later statements reach the live tables again.
    assert db.fetch_value(stored, "SELECT current_schema()") == "public"
