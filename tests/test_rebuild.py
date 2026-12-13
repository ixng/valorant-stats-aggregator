"""Tests for rebuilding the database from its archive of raw responses.

Each test stores a couple of matches through ingest.save_match, exactly as an
API run would, into a file in pytest's tmp_path. The rebuild then reads only
that file's archive.
"""

import pytest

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


@pytest.fixture
def old_path(tmp_path):
    """A database file holding two matches stored the ordinary way."""
    path = tmp_path / "old.db"
    conn = db.connect(path)
    db.create_tables(conn)
    db.prefill_maps(conn, MAPS)
    db.save_account(conn, ME, "me", "tag")
    ingest.save_match(conn, api_match("match-1", "e9a1", kills=12))
    ingest.save_match(conn, api_match("match-2", "e11a5", kills=30))
    conn.close()
    return path


@pytest.fixture
def rebuilt(old_path):
    """An in-memory database rebuilt from old_path's archive."""
    source = db.connect(old_path)
    target = db.connect(":memory:")
    replayed = rebuild.rebuild(source, target, MAPS)
    source.close()
    assert replayed == 2
    yield target
    target.close()


def test_rebuild_reproduces_every_table(rebuilt, old_path):
    assert rebuild.differences(rebuilt, old_path) == []
    # Per-appearance kills before the match count, so an empty rebuild of an
    # empty source cannot pass.
    assert db.headline_stats(rebuilt)["kills"] == 42
    assert db.headline_stats(rebuilt)["matches"] == 2
    # One kill event per match, replayed into the weapon table too.
    weapon_kills = rebuilt.execute("SELECT SUM(kills) FROM weapon_kills").fetchone()
    assert weapon_kills[0] == 2


def test_rebuild_fills_a_column_the_old_file_lacked(tmp_path, old_path):
    """The case the script exists for: a column added after matches were stored."""
    conn = db.connect(old_path)
    conn.execute("ALTER TABLE performances DROP COLUMN account_level")
    conn.close()

    source = db.connect(old_path)
    target = db.connect(":memory:")
    rebuild.rebuild(source, target, MAPS)
    source.close()

    levels = target.execute("SELECT DISTINCT account_level FROM performances")
    levels = levels.fetchall()
    # The missing column is not a difference; every other column still is checked.
    assert rebuild.differences(target, old_path) == []
    assert [row[0] for row in levels] == [200]
    assert db.headline_stats(target, season="e11a5")["kills"] == 30


def test_a_table_the_old_file_lacked_is_not_a_difference(rebuilt, old_path):
    """tiers did not exist before 1.2; a rebuild adding it must still be accepted."""
    conn = db.connect(old_path)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("DROP TABLE tiers")
    conn.close()

    assert rebuild.differences(rebuilt, old_path) == []
    tiers = rebuilt.execute("SELECT name FROM tiers").fetchall()
    assert [row["name"] for row in tiers] == ["Diamond 2"]


def test_a_rebuilt_database_comes_with_planner_statistics(rebuilt):
    counts = dict(rebuilt.execute("SELECT tbl, stat FROM sqlite_stat1"))

    # Two matches, two players each.
    assert counts["performances"].split()[0] == "4"


def test_differences_reports_a_changed_value(rebuilt, old_path):
    """Without this, an empty result could mean the comparison never ran."""
    rebuilt.execute(
        "UPDATE performances SET kills = kills + 1 WHERE puuid = :me", {"me": ME}
    )
    rebuilt.commit()

    assert rebuild.differences(rebuilt, old_path) == [("performances", 2, 2)]


def test_rebuild_gives_agents_their_roles(old_path):
    source = db.connect(old_path)
    target = db.connect(":memory:")
    rebuild.rebuild(source, target, MAPS, [("agent-jett", "Jett", "Duelist")])
    source.close()

    (row,) = db.split_stats(target, "role")
    target.close()

    assert (row["split_value"], row["kills"]) == ("Duelist", 42)


def test_rebuild_carries_each_accounts_synced_through(old_path):
    """Without it, the first ingest after a rebuild sweeps every account's whole window."""
    conn = db.connect(old_path)
    db.set_synced_through(conn, ME, "2026-09-01T12:00:00.38Z")
    conn.close()

    source = db.connect(old_path)
    target = db.connect(":memory:")
    rebuild.rebuild(source, target, MAPS)
    source.close()

    assert db.synced_through(target, ME) == "2026-09-01T12:00:00.38Z"
    assert rebuild.differences(target, old_path) == []


def test_rebuild_accepts_a_source_from_before_synced_through(old_path):
    conn = db.connect(old_path)
    conn.execute("ALTER TABLE accounts DROP COLUMN synced_through")
    conn.close()

    source = db.connect(old_path)
    target = db.connect(":memory:")
    rebuild.rebuild(source, target, MAPS)
    source.close()

    assert db.synced_through(target, ME) is None
    assert rebuild.differences(target, old_path) == []
