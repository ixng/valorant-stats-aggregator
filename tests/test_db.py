"""Tests for the schema, the writes and the aggregation queries.

Every test gets its own in-memory database built from the real schema, so
nothing here depends on valstats.db existing and no test can contaminate
another.
"""

import re
from datetime import date, datetime

import pytest
from conftest import MATE, ME, STRANGER, add_match
from django.db import IntegrityError

import db

# ----------------------------------------------------------------------------
# The per-match counting rule
# ----------------------------------------------------------------------------


def test_shared_match_counts_once_for_the_combined_view(conn):
    """Two tracked accounts in one match is one match, not two.

    This is the bug the real database had: 615 performance rows across 493
    matches, because the accounts queue together.
    """
    add_match(conn, "match-shared", [(ME, {}), (MATE, {})])

    totals = db.headline_stats(conn)

    assert totals["kills"] == 40
    assert totals["matches"] == 1


def test_shared_match_sums_both_appearances(conn):
    """The two grains in one row.

    matches counts distinct ids, but kills, score and rounds stay per
    appearance, so ACS over a shared match uses both players' scores and
    both players' rounds.
    """
    add_match(conn, "match-shared", [(ME, {}), (MATE, {})])

    combined = db.headline_stats(conn)
    mine = db.headline_stats(conn, [ME])

    # Both rows join to the same single teams row, so its 20 rounds are
    # counted once per appearance: 4000 score and 20 rounds each.
    assert combined["score"] == 8000
    assert combined["rounds"] == 40
    assert mine["score"] == 4000
    assert mine["rounds"] == 20

    # Numerator and denominator both doubled, so the rate is the same either
    # way. Counting the rounds once while summing both scores gives 400.
    assert combined["score"] / combined["rounds"] == mine["score"] / mine["rounds"]


def test_untracked_players_are_excluded(conn):
    """A performance row whose puuid is not in accounts contributes nothing."""
    # STRANGER stands for the nine other players a stored match really holds.
    # No save_account call, so the JOIN on accounts drops the row.
    add_match(conn, "match-shared", [(ME, {}), (MATE, {}), (STRANGER, {})])

    stored_rows = db.fetch_value(conn, "SELECT COUNT(*) FROM performances")
    totals = db.headline_stats(conn)

    # Three rows in, two out. The stored count separates "the join excluded
    # them" from "the insert never happened".
    assert stored_rows == 3
    assert totals["kills"] == 40


# ----------------------------------------------------------------------------
# Choosing a subset of accounts
# ----------------------------------------------------------------------------

ALT = "puuid-alt"


def three_accounts(conn):
    """ME and MATE queue together once; ALT plays alone."""
    db.save_account(conn, ALT, "alt", "tag")
    add_match(conn, "match-shared", [(ME, {}), (MATE, {})])
    add_match(conn, "match-alt", [(ALT, {"kills": 7})])


def test_a_subset_combines_only_the_accounts_chosen(conn):
    three_accounts(conn)

    pair = db.headline_stats(conn, [ME, MATE])
    everyone = db.headline_stats(conn)

    # Kills before matches: the pair's shared match is still one match, and
    # ALT's 7 kills are in the full view but not the pair's.
    assert pair["kills"] == 40
    assert pair["matches"] == 1
    assert everyone["kills"] == 47
    assert everyone["matches"] == 2


def test_an_empty_selection_matches_nothing_not_everything(conn):
    """[] is "none chosen". Treating it as None would show the whole history."""
    three_accounts(conn)

    nothing = db.headline_stats(conn, [])

    assert db.headline_stats(conn)["kills"] == 47
    assert nothing["kills"] is None
    assert nothing["matches"] == 0
    assert db.split_stats(conn, "agent", []) == []
    assert db.standings(conn, []) == []


@pytest.mark.parametrize(
    "query",
    [
        lambda conn, puuids: db.headline_stats(conn, puuids),
        lambda conn, puuids: db.split_stats(conn, "map", puuids),
        lambda conn, puuids: db.standings(conn, puuids),
    ],
    ids=["headline_stats", "split_stats", "standings"],
)
def test_a_bare_string_is_refused(conn, query):
    """A string iterates by character and would silently match nothing."""
    with pytest.raises(TypeError, match="not a bare string"):
        query(conn, ME)


def test_an_untracked_account_in_the_selection_adds_nothing(conn):
    add_match(conn, "match-shared", [(ME, {}), (STRANGER, {"kills": 99})])

    assert db.headline_stats(conn, [ME, STRANGER])["kills"] == 20


def test_splits_and_standings_take_the_same_selection(conn):
    three_accounts(conn)

    (jett,) = db.split_stats(conn, "agent", [MATE, ALT])
    names = [row["name"] for row in db.standings(conn, [MATE, ALT])]

    assert jett["kills"] == 27
    assert jett["matches"] == 2
    assert names == ["alt", "mate"]


def test_any_collection_of_puuids_is_accepted(conn):
    three_accounts(conn)

    for chosen in ([ME, ALT], (ME, ALT), {ME, ALT}, (p for p in [ME, ALT])):
        assert db.headline_stats(conn, chosen)["kills"] == 27


def test_a_large_selection_is_accepted(conn):
    """One placeholder per PUUID; SQLite allows 32,766, far past any real user."""
    three_accounts(conn)
    many = [f"puuid-unknown-{n}" for n in range(5000)] + [ALT]

    assert db.headline_stats(conn, many)["kills"] == 7


# ----------------------------------------------------------------------------
# Filtering and idempotency
# ----------------------------------------------------------------------------


def test_other_queues_are_excluded(conn):
    """A deathmatch has no rounds and would make ACS meaningless."""
    add_match(conn, "match-comp", [(ME, {})])
    add_match(conn, "match-dm", [(ME, {})], queue_id="deathmatch")

    competitive = db.headline_stats(conn)
    deathmatch = db.headline_stats(conn, queue_id="deathmatch")

    # Querying the deathmatch explicitly proves it was stored, so a failed
    # insert cannot masquerade as a working filter.
    assert competitive["matches"] == 1
    assert competitive["kills"] == 20
    assert deathmatch["matches"] == 1


def test_storing_a_match_twice_changes_nothing(conn):
    """Ingestion re-fetches matches it has already seen on every run."""
    add_match(conn, "match-twice", [(ME, {})])
    first = dict(db.headline_stats(conn))

    add_match(conn, "match-twice", [(ME, {})])
    second = dict(db.headline_stats(conn))

    # Comparing whole rows catches a double count in any column, not just the
    # ones other tests name.
    assert first == second
    assert db.fetch_value(conn, "SELECT COUNT(*) FROM performances") == 1


def test_season_filter_keeps_only_that_act(conn):
    """Without it every figure averages two years of play into one number."""
    add_match(conn, "match-now", [(ME, {"kills": 30})], season="e11a5")
    add_match(conn, "match-then", [(ME, {"kills": 10})], season="e9a1")

    current = db.headline_stats(conn, season="e11a5")
    every_act = db.headline_stats(conn)

    # Kills first: matches == 1 would also hold if the filter matched nothing
    # and the arrange had stored one match.
    assert current["kills"] == 30
    assert current["matches"] == 1
    assert every_act["kills"] == 40


def test_season_filter_applies_to_splits(conn):
    add_match(conn, "match-now", [(ME, {"kills": 30})], season="e11a5")
    add_match(conn, "match-then", [(ME, {"kills": 10})], season="e9a1")

    (jett,) = db.split_stats(conn, "agent", season="e9a1")

    assert jett["kills"] == 10
    assert jett["matches"] == 1


def test_seasons_are_ordered_by_when_they_were_played(conn):
    """Act codes do not sort as text: "e9a1" > "e11a5"."""
    add_match(conn, "match-1", [(ME, {})], season="e9a1", started_at="2024-07-01")
    add_match(conn, "match-2", [(ME, {})], season="e11a5", started_at="2026-09-01")
    add_match(conn, "match-3", [(ME, {})], season="e11a5", started_at="2026-09-02")
    add_match(conn, "match-dm", [(ME, {})], season="e11a6", queue_id="deathmatch")

    rows = [(row["season"], row["matches"]) for row in db.seasons(conn)]

    assert rows == [("e11a5", 2), ("e9a1", 1)]


def test_damage_received_is_summed_per_appearance(conn):
    add_match(conn, "match-shared", [(ME, {}), (MATE, {"damage_received_enemy": 1000})])

    totals = db.headline_stats(conn)

    assert totals["damage_received"] == 3500
    assert totals["damage"] == 5800


def test_damage_is_enemy_only_not_the_apis_dealt(conn):
    """ADR and DDΔ read the enemy-only sums, which is what Tracker.gg shows."""
    add_match(conn, "match-1", [(ME, {"damage_dealt": 9999, "damage_received": 9999})])

    totals = db.headline_stats(conn)

    assert totals["damage"] == 2900
    assert totals["damage_received"] == 2500


def test_round_figures_are_summed_per_appearance(conn):
    add_match(conn, "match-shared", [(ME, {"aces": 1}), (MATE, {"kast_rounds": 10})])

    totals = db.headline_stats(conn)

    assert totals["kast_rounds"] == 24
    assert totals["aces"] == 1
    assert totals["flawless_rounds"] == 2


# ----------------------------------------------------------------------------
# Rank and level
# ----------------------------------------------------------------------------


def standing(conn, puuid=ME, season=None):
    (row,) = db.standings(conn, [puuid], season)
    return row


def test_peak_is_the_highest_rank_not_the_latest(conn):
    add_match(conn, "match-1", [(ME, {"tier_id": 21})], started_at="2026-09-01")
    add_match(conn, "match-2", [(ME, {"tier_id": 19})], started_at="2026-09-02")

    row = standing(conn)

    assert row["current_tier"] == "Diamond 2"
    assert row["peak_tier"] == "Ascendant 1"
    assert row["peak_tier_id"] == 21


def test_other_queues_do_not_set_the_rank(conn):
    """Every non-competitive queue reports tier 0, which would read as unranked."""
    add_match(conn, "match-comp", [(ME, {})], started_at="2026-09-01")
    add_match(
        conn,
        "match-dm",
        [(ME, {"tier_id": 0})],
        queue_id="deathmatch",
        started_at="2026-09-02",
    )

    assert standing(conn)["current_tier"] == "Diamond 2"


def test_season_scopes_rank_and_level(conn):
    add_match(
        conn,
        "match-then",
        [(ME, {"tier_id": 16, "account_level": 90})],
        season="e9a1",
        started_at="2024-08-01",
    )
    add_match(conn, "match-now", [(ME, {"tier_id": 21})], started_at="2026-09-01")

    then = standing(conn, season="e9a1")

    assert then["current_tier"] == "Platinum 2"
    assert then["peak_tier"] == "Platinum 2"
    assert then["level"] == 90
    assert standing(conn)["peak_tier"] == "Ascendant 1"


def test_level_skips_zero_and_reads_every_queue(conn):
    """The API sends level 0 for some matches; a deathmatch still has a real level."""
    add_match(conn, "match-1", [(ME, {"account_level": 200})], started_at="2026-09-01")
    add_match(
        conn,
        "match-2",
        [(ME, {"account_level": 205})],
        queue_id="deathmatch",
        started_at="2026-09-02",
    )
    add_match(conn, "match-3", [(ME, {"account_level": 0})], started_at="2026-09-03")

    assert standing(conn)["level"] == 205


def test_an_account_with_no_matches_still_gets_a_row(conn):
    """None rather than a missing row, so a caller listing accounts loses none."""
    add_match(conn, "match-1", [(ME, {})])

    rows = {row["name"]: row for row in db.standings(conn)}

    assert rows["me"]["current_tier"] == "Diamond 2"
    assert rows["mate"]["current_tier"] is None
    assert rows["mate"]["level"] is None


# ----------------------------------------------------------------------------
# Attack and defence
# ----------------------------------------------------------------------------


def add_rounds(conn, match_id, rounds, puuid=ME):
    """Store rounds of one match: (attacking team, winning team, kills) each.

    A fourth value, if given, is the weapon carried that round; otherwise a Vandal.
    """
    db.insert_rounds(
        conn,
        [
            {
                "match_id": match_id,
                "round_number": number,
                "winning_team": winner,
                "result": "Elimination",
                "ceremony": None,
                "attacking_team": attacker,
                "planted": 0,
                "plant_site": None,
                "defused": 0,
            }
            for number, (attacker, winner, *_) in enumerate(rounds)
        ],
    )
    db.insert_round_performances(
        conn,
        [
            {
                "match_id": match_id,
                "round_number": number,
                "puuid": puuid,
                "score": 200,
                "kills": kills,
                "deaths": 1,
                "assists": 0,
                "headshots": 1,
                "bodyshots": 3,
                "legshots": 0,
                "damage_enemy": 150,
                "damage_received_enemy": 100,
                "survived": 0,
                "traded": 0,
                "kast": int(kills > 0),
                "ace": 0,
                "loadout_value": 3900,
                "weapon": weapon[0] if weapon else "Vandal",
                "was_afk": 0,
            }
            for number, (_, _, kills, *weapon) in enumerate(rounds)
        ],
    )


def test_side_stats_splits_rounds_by_who_attacked(conn):
    """ME is on Blue: attacking in round 0 and won, defending in rounds 1 and 2."""
    add_match(conn, "match-1", [(ME, {})])
    add_rounds(
        conn, "match-1", [("Blue", "Blue", 2), ("Red", "Red", 0), ("Red", "Blue", 1)]
    )

    sides = {row["side"]: row for row in db.side_stats(conn)}

    assert sides["attack"]["kills"] == 2
    assert sides["attack"]["rounds"] == 1
    assert sides["attack"]["rounds_won"] == 1
    assert sides["defence"]["kills"] == 1
    assert sides["defence"]["rounds"] == 2
    assert sides["defence"]["rounds_won"] == 1


def test_side_stats_leaves_out_rounds_with_no_known_side(conn):
    add_match(conn, "match-1", [(ME, {})])
    add_rounds(conn, "match-1", [("Blue", "Blue", 2), (None, "Blue", 5)])

    sides = {row["side"]: row for row in db.side_stats(conn)}

    assert sides["attack"]["kills"] == 2
    assert list(sides) == ["attack"]


def test_side_stats_takes_the_same_filters(conn):
    add_match(conn, "match-comp", [(ME, {})])
    add_rounds(conn, "match-comp", [("Blue", "Blue", 2)])
    add_match(conn, "match-dm", [(ME, {})], queue_id="deathmatch")
    add_rounds(conn, "match-dm", [("Blue", "Blue", 9)])

    (attack,) = db.side_stats(conn)

    assert attack["kills"] == 2
    assert db.side_stats(conn, [MATE]) == []
    assert db.side_stats(conn, season="e9a1") == []


# ----------------------------------------------------------------------------
# Roles
# ----------------------------------------------------------------------------

ROLES = [("agent-jett", "Jett", "Duelist"), ("agent-sova", "Sova", "Initiator")]


def add_agents(conn, *agent_ids):
    db.insert_agents(
        conn, [{"agent_id": agent_id, "name": agent_id} for agent_id in agent_ids]
    )


def test_roles_are_set_and_the_apis_name_is_kept(conn):
    db.set_agent_roles(conn, [("agent-jett", "Jett (config)", "Duelist")])

    row = db.fetch_one(
        conn, "SELECT name, role FROM agents WHERE agent_id = 'agent-jett'"
    )

    assert row == {"name": "Jett", "role": "Duelist"}


def test_an_agent_nobody_played_is_not_added(conn):
    db.set_agent_roles(conn, ROLES)

    names = db.fetch_all(conn, "SELECT agent_id FROM agents")

    assert [row["agent_id"] for row in names] == ["agent-jett"]


def test_a_match_never_clears_a_role(conn):
    add_agents(conn, "agent-sova")
    db.set_agent_roles(conn, ROLES)
    db.insert_agents(conn, [{"agent_id": "agent-sova", "name": "Sova"}])

    role = db.fetch_value(conn, "SELECT role FROM agents WHERE agent_id = 'agent-sova'")

    assert role == "Initiator"


def test_role_split_groups_agents_and_files_the_roleless_as_unknown(conn):
    add_agents(conn, "agent-sova", "agent-new")
    db.set_agent_roles(conn, ROLES)
    add_match(conn, "match-1", [(ME, {"kills": 10})])
    add_match(conn, "match-2", [(ME, {"kills": 20, "agent_id": "agent-sova"})])
    add_match(conn, "match-3", [(ME, {"kills": 30, "agent_id": "agent-new"})])

    rows = {row["split_value"]: row for row in db.split_stats(conn, "role")}

    assert {role: row["kills"] for role, row in rows.items()} == {
        "Duelist": 10,
        "Initiator": 20,
        "Unknown": 30,
    }


def test_role_split_counts_a_shared_match_once_per_role(conn):
    """Two accounts on duelists in one match: one Duelist match, both kill counts."""
    db.set_agent_roles(conn, ROLES)
    add_match(conn, "match-1", [(ME, {"kills": 10}), (MATE, {"kills": 5})])

    (duelist,) = db.split_stats(conn, "role")

    assert (duelist["matches"], duelist["kills"]) == (1, 15)


def test_agents_without_role_names_only_what_a_tracked_account_played(conn):
    db.insert_agents(
        conn,
        [
            {"agent_id": "agent-new", "name": "Newcomer"},
            {"agent_id": "agent-other", "name": "Stranger's pick"},
            {"agent_id": "agent-dm", "name": "Deathmatch only"},
        ],
    )
    db.set_agent_roles(conn, ROLES)
    add_match(
        conn,
        "match-1",
        [(ME, {"agent_id": "agent-new"}), (STRANGER, {"agent_id": "agent-other"})],
    )
    add_match(conn, "match-dm", [(ME, {"agent_id": "agent-dm"})], queue_id="deathmatch")

    assert db.agents_without_role(conn) == ["Newcomer"]


# ----------------------------------------------------------------------------
# Weapons
# ----------------------------------------------------------------------------


def add_weapon_kills(conn, match_id, kills, puuid=ME):
    """Store one player's kills in a match: {weapon: (type, kills)}."""
    db.insert_weapon_kills(
        conn,
        [
            {
                "match_id": match_id,
                "puuid": puuid,
                "weapon": weapon,
                "weapon_type": kind,
                "kills": count,
            }
            for weapon, (kind, count) in kills.items()
        ],
    )


def test_weapon_stats_keeps_kills_with_apart_from_rounds_carried(conn):
    """Round 0 with a Vandal, round 1 with a Sheriff; one kill made by an ultimate."""
    add_match(conn, "match-1", [(ME, {})])
    add_rounds(
        conn,
        "match-1",
        [("Blue", "Blue", 2, "Vandal"), ("Red", "Red", 1, "Sheriff")],
    )
    add_weapon_kills(
        conn,
        "match-1",
        {
            "Vandal": ("Weapon", 1),
            "Blade Storm": ("Ability", 1),
            "Sheriff": ("Weapon", 1),
        },
    )

    rows = {row["weapon"]: row for row in db.weapon_stats(conn)}

    assert rows["Vandal"]["kills"] == 1
    assert rows["Vandal"]["rounds"] == 1
    assert rows["Vandal"]["rounds_won"] == 1
    # Every kill in the round it was carried in, not only its own.
    assert rows["Vandal"]["round_kills"] == 2
    assert rows["Vandal"]["damage"] == 150
    assert rows["Sheriff"]["rounds_won"] == 0
    assert rows["Blade Storm"]["weapon_type"] == "Ability"
    assert rows["Blade Storm"]["rounds"] == 0


def test_a_weapon_only_carried_still_gets_a_row(conn):
    add_match(conn, "match-1", [(ME, {})])
    add_rounds(conn, "match-1", [("Blue", "Blue", 0, "Odin")])

    (row,) = db.weapon_stats(conn)

    assert (row["weapon"], row["weapon_type"], row["kills"]) == ("Odin", "Weapon", 0)
    assert row["rounds"] == 1


def test_weapon_stats_sums_per_appearance_and_takes_the_same_filters(conn):
    add_match(conn, "match-1", [(ME, {}), (MATE, {}), (STRANGER, {})])
    for puuid in (ME, MATE, STRANGER):
        add_weapon_kills(conn, "match-1", {"Vandal": ("Weapon", 3)}, puuid=puuid)
    add_match(conn, "match-dm", [(ME, {})], queue_id="deathmatch")
    add_weapon_kills(conn, "match-dm", {"Vandal": ("Weapon", 30)})

    assert db.weapon_stats(conn)[0]["kills"] == 6
    assert db.weapon_stats(conn, [ME])[0]["kills"] == 3
    assert db.weapon_stats(conn, season="e9a1") == []
    assert db.weapon_stats(conn, queue_id="deathmatch")[0]["kills"] == 30


# ----------------------------------------------------------------------------
# Edge cases and the split allowlist
# ----------------------------------------------------------------------------


# ----------------------------------------------------------------------------
# Date ranges
# ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,bound",
    [
        ("2026-09-01", "2026-09-01T00:00:00"),
        ("2026-09-01T18:30", "2026-09-01T18:30:00"),
        ("2026-09-01T18:30:00Z", "2026-09-01T18:30:00"),
        ("2026-09-01T19:30:00+01:00", "2026-09-01T18:30:00"),
        (date(2026, 9, 1), "2026-09-01T00:00:00"),
        # No offset on purpose: a naive datetime is read as UTC.
        (datetime(2026, 9, 1, 18, 30), "2026-09-01T18:30:00"),  # noqa: DTZ001
        (None, None),
    ],
)
def test_time_bound_reads_dates_and_times_as_utc(value, bound):
    assert db.time_bound(value) == bound


@pytest.mark.parametrize(
    "value,message",
    [("September", "not a date or time"), ("2026-09-01T18:30:00.5", "fraction")],
)
def test_time_bound_refuses_what_it_cannot_compare(value, message):
    with pytest.raises(ValueError, match=message):
        db.time_bound(value)


def matches_at(conn, *times):
    """Store one match for ME at each time, with kills 1, 2, 4... to tell them apart."""
    for position, started_at in enumerate(times):
        add_match(
            conn,
            f"match-{position}",
            [(ME, {"kills": 2**position})],
            started_at=started_at,
        )


def test_start_is_included_and_end_is_not(conn):
    """A whole day by date, so the last second of the day is in and midnight after is out."""
    matches_at(
        conn,
        "2026-09-30T23:59:59.999Z",  # 1
        "2026-10-01T00:00:00.1Z",  # 2
        "2026-10-24T23:59:12.38Z",  # 4
        "2026-10-25T00:00:00.12Z",  # 8
    )

    october = db.headline_stats(conn, start="2026-10-01", end="2026-10-25")

    assert october["kills"] == 2 + 4
    assert october["matches"] == 2


def test_fractions_of_a_second_of_any_length_fall_in_their_second(conn):
    """Stored times trim the fraction to 1-3 digits. All three sort after the whole second."""
    matches_at(
        conn,
        "2026-10-24T00:31:20.9Z",  # 1
        "2026-10-24T00:31:21.3Z",  # 2
        "2026-10-24T00:31:21.38Z",  # 4
        "2026-10-24T00:31:21.381Z",  # 8
        "2026-10-24T00:31:22.1Z",  # 16
    )

    second = db.headline_stats(
        conn, start="2026-10-24T00:31:21", end="2026-10-24T00:31:22"
    )

    assert second["kills"] == 2 + 4 + 8


def test_a_range_combines_with_a_season(conn):
    add_match(
        conn, "match-1", [(ME, {"kills": 1})], started_at="2026-09-01T12:00:00.1Z"
    )
    add_match(
        conn,
        "match-2",
        [(ME, {"kills": 2})],
        started_at="2026-09-02T12:00:00.1Z",
        season="e11a6",
    )

    both = db.headline_stats(conn, season="e11a6", start="2026-09-01")

    assert both["kills"] == 2


@pytest.mark.parametrize(
    "query",
    [
        lambda conn, **dates: db.split_stats(conn, "agent", **dates),
        lambda conn, **dates: db.agent_map_stats(conn, **dates),
        lambda conn, **dates: db.side_stats(conn, **dates),
        lambda conn, **dates: db.weapon_stats(conn, **dates),
        lambda conn, **dates: db.match_series(conn, **dates),
        lambda conn, **dates: [
            row for row in db.standings(conn, [ME], **dates) if row["level"]
        ],
    ],
    ids=["split", "agent_map", "side", "weapon", "series", "standings"],
)
def test_every_query_honours_the_range(conn, query):
    add_match(conn, "match-1", [(ME, {})], started_at="2026-09-01T12:00:00.1Z")
    add_rounds(conn, "match-1", [("Blue", "Blue", 2)])
    add_weapon_kills(conn, "match-1", {"Vandal": ("Weapon", 2)})

    assert query(conn, start="2026-09-01", end="2026-09-02")
    assert query(conn, start="2026-09-02") == []
    assert query(conn, end="2026-09-01") == []


def test_standings_with_an_end_are_as_of_then(conn):
    add_match(
        conn, "match-1", [(ME, {"tier_id": 16})], started_at="2026-09-01T12:00:00.1Z"
    )
    add_match(
        conn, "match-2", [(ME, {"tier_id": 21})], started_at="2026-10-01T12:00:00.1Z"
    )

    (then,) = db.standings(conn, [ME], end="2026-10-01")

    assert then["current_tier"] == "Platinum 2"
    assert then["peak_tier"] == "Platinum 2"


# ----------------------------------------------------------------------------
# Trends
# ----------------------------------------------------------------------------


def test_month_split_is_by_utc_month_oldest_first(conn):
    add_match(
        conn, "match-oct", [(ME, {"kills": 1})], started_at="2026-10-01T00:00:00.1Z"
    )
    add_match(
        conn, "match-sep", [(ME, {"kills": 2})], started_at="2026-09-30T23:59:59.9Z"
    )
    add_match(
        conn, "match-sep2", [(ME, {"kills": 4})], started_at="2026-09-02T12:00:00.1Z"
    )

    rows = [(row["split_value"], row["kills"]) for row in db.split_stats(conn, "month")]

    assert rows == [("2026-09", 6), ("2026-10", 1)]


def test_act_split_goes_by_when_acts_were_played_not_by_name(conn):
    """ "e9a1" sorts after "e11a5" as text, but was played first."""
    add_match(conn, "match-1", [(ME, {})], season="e11a5", started_at="2026-09-01")
    add_match(conn, "match-2", [(ME, {})], season="e11a5", started_at="2026-09-02")
    add_match(conn, "match-3", [(ME, {})], season="e9a1", started_at="2024-07-01")

    rows = [(row["split_value"], row["matches"]) for row in db.split_stats(conn, "act")]

    assert rows == [("e9a1", 1), ("e11a5", 2)]


# ----------------------------------------------------------------------------
# Agents by map, and match by match
# ----------------------------------------------------------------------------


def test_agent_map_rows_add_up_to_the_agent_row(conn):
    db.insert_map(conn, {"map_id": "map-bind", "name": "Bind", "is_standard_map": 1})
    add_match(conn, "match-1", [(ME, {"kills": 1}), (MATE, {"kills": 2})])
    add_match(conn, "match-2", [(ME, {"kills": 4})])
    db.execute(
        conn, "UPDATE matches SET map_id = 'map-bind' WHERE match_id = 'match-2'"
    )

    pairs = db.agent_map_stats(conn)
    (jett,) = db.split_stats(conn, "agent")

    assert [
        (row["agent"], row["map"], row["matches"], row["kills"]) for row in pairs
    ] == [
        ("Jett", "Ascent", 1, 3),
        ("Jett", "Bind", 1, 4),
    ]
    assert sum(row["matches"] for row in pairs) == jett["matches"]
    assert sum(row["kills"] for row in pairs) == jett["kills"]


def test_match_series_is_newest_first_one_row_per_appearance(conn):
    add_match(
        conn, "match-old", [(ME, {"kills": 1})], started_at="2026-09-01T12:00:00.1Z"
    )
    add_match(
        conn,
        "match-new",
        [(ME, {"kills": 2}), (MATE, {"kills": 4})],
        started_at="2026-09-02T12:00:00.1Z",
        won=0,
        rounds_won=9,
        rounds_lost=13,
    )

    rows = db.match_series(conn)

    assert [(row["match_id"], row["name"], row["kills"]) for row in rows] == [
        ("match-new", "mate", 4),
        ("match-new", "me", 2),
        ("match-old", "me", 1),
    ]
    newest = rows[0]
    assert (newest["matches"], newest["wins"], newest["rounds"]) == (1, 0, 22)
    assert (newest["team_rounds_won"], newest["team_rounds_lost"]) == (9, 13)
    assert (newest["agent"], newest["map"]) == ("Jett", "Ascent")


def test_match_series_limit_keeps_the_newest(conn):
    matches_at(
        conn,
        "2026-09-01T00:00:00.1Z",
        "2026-09-02T00:00:00.1Z",
        "2026-09-03T00:00:00.1Z",
    )

    assert [row["kills"] for row in db.match_series(conn, limit=2)] == [4, 2]
    assert len(db.match_series(conn, limit=None)) == 3
    with pytest.raises(ValueError, match="at least 1"):
        db.match_series(conn, limit=0)


def test_empty_database_returns_zero_matches(conn):
    """What report.format_row's guard is defending against."""
    stats_row = db.headline_stats(conn)
    total_matches = stats_row["matches"]
    total_kills = stats_row["kills"]
    assert total_kills is None
    assert total_matches == 0


def test_split_stats_rejects_an_unknown_split(conn):
    """The allowlist. A caller's split name is only ever a dict key."""
    with pytest.raises(
        ValueError,
        match=re.escape(
            "unknown split 'agents', expected one of "
            "['act', 'agent', 'map', 'month', 'role']"
        ),
    ):
        db.split_stats(conn, "agents")


def test_refreshing_statistics_records_counts_and_changes_no_data(conn):
    """ANALYZE writes sqlite_stat1 for the planner; the figures must not move."""
    add_match(conn, "match-shared", [(ME, {}), (MATE, {})])
    before = dict(db.headline_stats(conn))

    db.refresh_statistics(conn)
    db.refresh_statistics(conn)

    counts = {
        row["tbl"]: row["stat"]
        for row in db.fetch_all(conn, "SELECT tbl, stat FROM sqlite_stat1")
    }
    assert counts["performances"].split()[0] == "2"
    assert dict(db.headline_stats(conn)) == before


def test_foreign_keys_are_enforced(conn):
    """Django turns on PRAGMA foreign_keys for every SQLite connection it opens.

    SQLite ignores foreign keys by default, and the setting does not live in
    the file, so a connection without the pragma would accept a match pointing
    at a map that does not exist. Every query now goes through Django's
    connection, so this catches the pragma going missing from it.
    """
    orphan = {
        "match_id": "match-orphan",
        "map_id": "map-haven",
        "queue_id": "competitive",
        "started_at": "2026-09-01T12:00:00Z",
        "season": "e11a5",
    }

    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint failed"):
        db.insert_match(conn, orphan)
