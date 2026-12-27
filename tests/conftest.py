"""Shared fixtures: a database with the real schema, and a way to fill it.

The schema comes from running the migrations, once per test run, into a
separate PostgreSQL test database. Each test runs inside a transaction that is
rolled back afterwards, so nothing depends on the real database and no test
can contaminate another.
"""

import pytest

import db as queries

# One player's stat line. Tests override only the fields they care about.
STATS = {
    "score": 4000,
    "kills": 20,
    "deaths": 20,
    "assists": 5,
    "first_bloods": 2,
    "headshots": 25,
    "bodyshots": 70,
    "legshots": 5,
    "damage_dealt": 3000,
    "damage_received": 2600,
    "damage_enemy": 2900,
    "damage_received_enemy": 2500,
    "kast_rounds": 14,
    "aces": 0,
    "flawless_rounds": 1,
    "account_level": 200,
    "tier_id": 19,
}

TIERS = {0: "Unrated", 16: "Platinum 2", 19: "Diamond 2", 21: "Ascendant 1"}

ME = "puuid-me"
MATE = "puuid-mate"
STRANGER = "puuid-stranger"


@pytest.fixture
def conn(db):
    """Django's test database, with the lookups every test needs, rolled back after.

    db is pytest-django's fixture, named as a parameter so pytest-django sees
    at collection time that the test needs a database. Asked for any other
    way, it can miss that, build no test database, and leave Django pointing
    at the real file. The db module is imported as queries for that reason.
    """
    connection = queries.connect()
    name = str(connection.settings_dict["NAME"])
    # Django names its test database test_ plus the real one's name.
    assert name.startswith("test_"), f"refusing to run a test against {name}"
    queries.insert_map(
        connection, {"map_id": "map-ascent", "name": "Ascent", "is_standard_map": 1}
    )
    queries.insert_queue(
        connection,
        {"queue_id": "competitive", "mode_type": "standard", "name": "Competitive"},
    )
    queries.insert_queue(
        connection, {"queue_id": "deathmatch", "mode_type": "dm", "name": "Deathmatch"}
    )
    queries.insert_agents(connection, [{"agent_id": "agent-jett", "name": "Jett"}])
    queries.insert_tiers(
        connection,
        [{"tier_id": tier_id, "name": name} for tier_id, name in TIERS.items()],
    )
    # ME and MATE are tracked. STRANGER deliberately is not, so a test can
    # prove that untracked players in a stored match contribute nothing.
    queries.save_account(connection, ME, "me", "tag")
    queries.save_account(connection, MATE, "mate", "tag")
    return connection


def add_match(
    conn,
    match_id,
    players,
    *,
    queue_id="competitive",
    started_at="2026-09-01T12:00:00Z",
    season="e11a5",
    won=1,
    rounds_won=13,
    rounds_lost=7,
):
    """Store one match with the given players, all on the Blue team.

    players is an iterable of (puuid, stat overrides). Everything a test does
    not name takes the value in STATS.
    """
    queries.insert_match(
        conn,
        {
            "match_id": match_id,
            "map_id": "map-ascent",
            "queue_id": queue_id,
            "started_at": started_at,
            "season": season,
        },
    )
    queries.insert_teams(
        conn,
        [
            {
                "match_id": match_id,
                "team_id": "Blue",
                "won": won,
                "rounds_won": rounds_won,
                "rounds_lost": rounds_lost,
            }
        ],
    )
    queries.insert_performances(
        conn,
        [
            {
                "match_id": match_id,
                "puuid": puuid,
                "team_id": "Blue",
                "agent_id": "agent-jett",
                **STATS,
                **overrides,
            }
            for puuid, overrides in players
        ],
    )
