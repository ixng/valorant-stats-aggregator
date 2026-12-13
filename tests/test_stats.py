"""Tests for stats.derive, the one pure function in the project.

derive touches no database and reads its input with ["..."], so a plain dict
is a valid substitute for a sqlite3.Row. That is the whole reason these tests
need no fixture, no connection and no teardown: the function's only input is
its argument.
"""

import pytest

import stats

# Chosen so every ratio is exact and checkable by hand.
BASELINE = {
    "matches": 10,
    "wins": 5,
    "kills": 100,
    "deaths": 50,
    "score": 4000,
    "rounds": 20,
    "damage": 3000,
    "damage_received": 2600,
    "kast_rounds": 14,
    "headshots": 25,
    "bodyshots": 70,
    "legshots": 5,
}


def totals(**overrides):
    """BASELINE with some fields replaced, so each test names only what it changes."""
    return {**BASELINE, **overrides}


# ----------------------------------------------------------------------------
# The arithmetic
# ----------------------------------------------------------------------------


def test_derive_computes_every_ratio():
    result = stats.derive(totals())

    assert result == {
        "matches": 10,
        "win_rate": 50.0,
        "kd": 2.0,
        "acs": 200.0,
        "adr": 150.0,
        "dd_delta": 20.0,
        "kast": 70.0,
        "hs_percent": 25.0,
    }


def test_derive_keeps_full_precision():
    COMPUTED_STATS = {
        "matches": 493,
        "win_rate": 100 * 255 / 493,
        "kd": 97 / 51,
        "acs": 4001 / 21,
        "adr": 3001 / 21,
        "dd_delta": (3001 - 2602) / 21,
        "kast": 100 * 15 / 21,
        "hs_percent": 100 * 25 / (25 + 70 + 6),
    }
    result = stats.derive(
        totals(
            matches=493,
            wins=255,
            kills=97,
            deaths=51,
            score=4001,
            rounds=21,
            damage=3001,
            damage_received=2602,
            kast_rounds=15,
            headshots=25,
            bodyshots=70,
            legshots=6,
        )
    )
    assert result == COMPUTED_STATS


def test_combined_acs_is_pooled_not_averaged():
    pooled_acs = 6800 / 45
    mean_of_both_matches_acs = ((5000 / 25) + (1800 / 20)) / 2
    assert pooled_acs != mean_of_both_matches_acs
    derived_pooled_acs = stats.derive(totals(score=6800, rounds=45))["acs"]
    assert derived_pooled_acs == pooled_acs


def test_dd_delta_goes_negative_when_more_damage_is_taken():
    """A delta, not a ratio, so a losing trade is a negative number, not None."""
    assert stats.derive(totals(damage=2000, damage_received=2600))["dd_delta"] == -30.0


def test_derive_branches_agree_on_keys():
    assert stats.derive(EMPTY).keys() == stats.derive(totals()).keys()


# ----------------------------------------------------------------------------
# Zero denominators
# ----------------------------------------------------------------------------

EMPTY = {
    "matches": 0,
    "wins": 0,
    "kills": None,
    "deaths": None,
    "score": None,
    "rounds": None,
    "damage": None,
    "damage_received": None,
    "kast_rounds": None,
    "headshots": None,
    "bodyshots": None,
    "legshots": None,
}


ZERO_CASES = [
    # A flawless match with deaths = 0
    ("no deaths", "kd", {"deaths": 0}),
    # A player who never fired. An AFK match produces this.
    ("no shots", "hs_percent", {"headshots": 0, "bodyshots": 0, "legshots": 0}),
]


def test_no_matches_gives_no_ratios():

    result = stats.derive(EMPTY)

    assert result["matches"] == 0

    # Tracks the declaration the guard builds its row from.
    undefined = [key for key, value in result.items() if value is None]
    assert undefined == list(stats.RATIOS)


@pytest.mark.parametrize(
    "affected,overrides",
    [(key, case) for _, key, case in ZERO_CASES],
    ids=[name for name, _, _ in ZERO_CASES],
)
def test_one_undefined_ratio_does_not_poison_the_row(affected, overrides):
    """The affected ratio is None and the other four are still numbers."""
    result = stats.derive(totals(**overrides))

    # One comparison covers both halves: the expected ratio is undefined and no
    # other one is. A failure prints both lists, naming the extra keys.
    undefined = [key for key, value in result.items() if value is None]
    assert undefined == [affected]


# ----------------------------------------------------------------------------
# Attack and defence
# ----------------------------------------------------------------------------

SIDE = {
    "side": "attack",
    "rounds": 40,
    "rounds_won": 22,
    "kills": 30,
    "deaths": 25,
    "score": 8000,
    "damage": 5600,
    "damage_received": 5200,
    "kast_rounds": 28,
    "headshots": 25,
    "bodyshots": 70,
    "legshots": 5,
}


def test_derive_side_is_per_round():
    assert stats.derive_side(SIDE) == {
        "rounds": 40,
        "round_win_rate": 55.0,
        "kd": 1.2,
        "acs": 200.0,
        "adr": 140.0,
        "dd_delta": 10.0,
        "kast": 70.0,
        "hs_percent": 25.0,
    }


def test_derive_side_with_no_rounds_gives_no_ratios():
    result = stats.derive_side({**SIDE, "rounds": 0})

    assert [key for key, value in result.items() if value is None] == list(
        stats.SIDE_RATIOS
    )


def test_weapon_rates_are_per_round_carried():
    row = {
        "kills": 30,
        "rounds": 40,
        "rounds_won": 22,
        "round_kills": 36,
        "damage": 6000,
    }

    derived = stats.derive_weapon(row, all_kills=120)

    assert derived == {
        "kill_share": 25.0,
        "round_win_rate": 55.0,
        "kpr": 0.9,
        "adr": 150.0,
    }


def test_a_weapon_never_carried_has_a_kill_share_and_no_round_rates():
    row = {"kills": 3, "rounds": 0, "rounds_won": 0, "round_kills": 0, "damage": 0}

    derived = stats.derive_weapon(row, all_kills=60)

    assert derived["kill_share"] == 5.0
    assert derived["round_win_rate"] is None
    assert derived["kpr"] is None
    assert derived["adr"] is None


# ----------------------------------------------------------------------------
# An agent's best map
# ----------------------------------------------------------------------------


def map_row(name, matches, wins, kills=20, deaths=20):
    return {
        **BASELINE,
        "map": name,
        "matches": matches,
        "wins": wins,
        "kills": kills,
        "deaths": deaths,
    }


def test_best_map_needs_the_minimum_matches():
    """A 2-0 map has the best win rate, but too few matches to count."""
    rows = [map_row("Ascent", 2, 2), map_row("Bind", 10, 6), map_row("Haven", 5, 2)]

    assert stats.best_map(rows) == "Bind"
    assert stats.best_map(rows, min_matches=1) == "Ascent"


def test_best_map_ties_go_to_more_matches_then_kd():
    by_matches = [map_row("Ascent", 6, 3), map_row("Bind", 10, 5)]
    by_kd = [map_row("Ascent", 10, 5, kills=20), map_row("Bind", 10, 5, kills=30)]

    assert stats.best_map(by_matches) == "Bind"
    assert stats.best_map(by_kd) == "Bind"


def test_no_deaths_ranks_above_any_kd():
    rows = [map_row("Ascent", 5, 3, kills=90), map_row("Bind", 5, 3, deaths=0)]

    assert stats.best_map(rows) == "Bind"


def test_no_map_with_enough_matches_has_no_best():
    assert stats.best_map([map_row("Ascent", 4, 4)]) is None
    assert stats.best_map([]) is None
