"""Tests for the values ingest.py works out itself rather than reading from the API."""

import ingest

ME = "puuid-me"
ENEMY = "puuid-enemy"
MATE = "puuid-mate"


def kill(round_number, time_ms, killer):
    """One kill event, with only the fields first_bloods reads."""
    return {
        "round": round_number,
        "time_in_round_in_ms": time_ms,
        "killer": {"puuid": killer},
    }


def test_first_blood_is_the_earliest_kill_not_the_first_listed():
    """The API lists kills in time order today; this must not depend on it."""
    match = {"kills": [kill(0, 9000, ENEMY), kill(0, 4000, ME), kill(0, 6000, MATE)]}

    assert ingest.first_bloods(match) == {ME: 1}


def test_a_tie_goes_to_the_kill_listed_first():
    """How the API's own rounds[].first_blood resolves two kills in one millisecond."""
    match = {"kills": [kill(0, 5000, MATE), kill(0, 5000, ENEMY)]}

    assert ingest.first_bloods(match) == {MATE: 1}


def test_first_bloods_are_counted_once_per_round():
    match = {
        "kills": [
            kill(0, 3000, ME),
            kill(0, 7000, ME),
            kill(1, 2500, ENEMY),
            kill(2, 8000, MATE),
            kill(2, 1500, ME),
        ]
    }

    # Round 0's second kill is not a first blood, and round 2's goes to the
    # later-listed but earlier kill.
    assert ingest.first_bloods(match) == {ME: 2, ENEMY: 1}


def test_a_match_with_no_kills_has_no_first_bloods():
    assert ingest.first_bloods({"kills": []}) == {}
