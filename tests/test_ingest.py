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


# ----------------------------------------------------------------------------
# Rounds
# ----------------------------------------------------------------------------

BLUE = ["blue-1", "blue-2"]
RED = ["red-1", "red-2"]


def death(round_number, time_ms, killer, victim, assistants=(), weapon=None):
    return {
        "round": round_number,
        "time_in_round_in_ms": time_ms,
        "killer": {"puuid": killer},
        "victim": {"puuid": victim},
        "assistants": [{"puuid": puuid} for puuid in assistants],
        "weapon": weapon,
    }


def a_round(damage=(), plant_by=None, winner="Blue", result="Elimination"):
    """One round in the API's shape. damage is (dealer, target, amount) triples."""
    return {
        "result": result,
        "winning_team": winner,
        "ceremony": "CeremonyDefault",
        "winning_team_role": None,
        "plant": {"player": {"puuid": plant_by}, "site": "A"} if plant_by else None,
        "defuse": None,
        "stats": [
            {
                "player": {"puuid": puuid},
                "stats": {
                    "score": 100,
                    "kills": 0,
                    "headshots": 0,
                    "bodyshots": 0,
                    "legshots": 0,
                },
                "damage_events": [
                    {"player": {"puuid": target}, "damage": amount}
                    for dealer, target, amount in damage
                    if dealer == puuid
                ],
                "economy": {"loadout_value": 3900},
                "was_afk": False,
            }
            for puuid in BLUE + RED
        ],
    }


def a_match(rounds, kills, queue="competitive"):
    return {
        "metadata": {
            "match_id": "match-1",
            "queue": {"id": queue, "name": queue.title()},
        },
        "players": [{"puuid": p, "team_id": "Blue"} for p in BLUE]
        + [{"puuid": p, "team_id": "Red"} for p in RED],
        "teams": [{"team_id": "Blue"}, {"team_id": "Red"}],
        "rounds": rounds,
        "kills": kills,
    }


def players_in(match):
    """round_facts' player rows, keyed by (round, puuid)."""
    _, rows = ingest.round_facts(match)
    return {(row["round_number"], row["puuid"]): row for row in rows}


def test_kast_counts_a_kill_an_assist_a_survival_or_a_trade():
    """blue-1 kills, blue-2 assists and dies, red-1 is traded, red-2 survives."""
    match = a_match(
        [a_round()],
        [
            death(0, 10_000, "red-1", "blue-2"),
            death(0, 11_000, "blue-1", "red-1", assistants=["blue-2"]),
        ],
    )

    rows = players_in(match)

    assert {p: rows[(0, p)]["kast"] for p in BLUE + RED} == dict.fromkeys(BLUE + RED, 1)
    assert rows[(0, "blue-2")]["traded"] == 1
    assert rows[(0, "red-1")]["survived"] == 0
    assert rows[(0, "red-1")]["traded"] == 0


def test_a_trade_must_come_within_the_window():
    late = ingest.TRADE_WINDOW_MS + 1
    match = a_match(
        [a_round()],
        [
            death(0, 10_000, "red-1", "blue-2"),
            death(0, 10_000 + late, "blue-1", "red-1"),
        ],
    )

    blue_2 = players_in(match)[(0, "blue-2")]

    assert blue_2["traded"] == 0
    assert blue_2["kast"] == 0


def test_kills_count_enemies_only_and_deaths_count_every_death():
    """A self-kill is no kill, and a revived player who dies again died twice."""
    match = a_match(
        [a_round()],
        [
            death(0, 5_000, "red-1", "red-1"),
            death(0, 6_000, "blue-1", "red-2"),
            death(0, 9_000, "blue-1", "red-2"),
        ],
    )

    rows = players_in(match)

    assert rows[(0, "red-1")]["kills"] == 0
    assert rows[(0, "red-1")]["deaths"] == 1
    assert rows[(0, "blue-1")]["kills"] == 2
    assert rows[(0, "red-2")]["deaths"] == 2


def test_damage_is_enemy_only():
    match = a_match(
        [a_round(damage=[("blue-1", "red-1", 140), ("blue-1", "blue-2", 30)])], []
    )

    rows = players_in(match)

    assert rows[(0, "blue-1")]["damage_enemy"] == 140
    assert rows[(0, "red-1")]["damage_received_enemy"] == 140
    assert rows[(0, "blue-2")]["damage_received_enemy"] == 0


def test_an_ace_is_every_enemy_killed_by_one_player():
    match = a_match(
        [a_round(), a_round()],
        [
            death(0, 1_000, "blue-1", "red-1"),
            death(0, 2_000, "blue-1", "red-2"),
            death(1, 1_000, "blue-1", "red-1"),
            death(1, 2_000, "blue-2", "red-2"),
        ],
    )

    rows = players_in(match)

    assert rows[(0, "blue-1")]["ace"] == 1
    assert rows[(1, "blue-1")]["ace"] == 0


def test_surrendered_rounds_are_not_stored():
    """Never played; counted, every player would survive them."""
    match = a_match([a_round(), a_round(result="Surrendered")], [])

    rounds, rows = ingest.round_facts(match)

    assert [r["round_number"] for r in rounds] == [0]
    assert {row["round_number"] for row in rows} == {0}


def test_flawless_is_a_round_won_without_losing_anyone():
    match = a_match(
        [a_round(winner="Blue"), a_round(winner="Blue")],
        [
            death(0, 1_000, "blue-1", "red-1"),
            death(1, 1_000, "red-1", "blue-2"),
        ],
    )
    rounds, rows = ingest.round_facts(match)

    sums = ingest.round_sums(match, rows, rounds)

    assert sums["blue-1"]["flawless_rounds"] == 1
    assert sums["red-1"]["flawless_rounds"] == 0


def test_sides_swap_at_half_time_and_alternate_in_overtime():
    """One Red plant in round 3 fixes every round, including overtime."""
    rounds = [a_round() for _ in range(26)]
    rounds[3] = a_round(plant_by="red-1")

    sides = ingest.attacking_teams(a_match(rounds, []))

    assert sides[0] == sides[11] == "Red"
    assert sides[12] == sides[23] == "Blue"
    assert sides[24] == "Red"
    assert sides[25] == "Blue"


def test_sides_are_unknown_without_evidence_or_when_it_disagrees():
    no_plants = a_match([a_round() for _ in range(13)], [])
    conflicting = [a_round() for _ in range(13)]
    conflicting[0] = a_round(plant_by="red-1")
    conflicting[1] = a_round(plant_by="blue-1")

    assert ingest.attacking_teams(no_plants) == {}
    assert ingest.attacking_teams(a_match(conflicting, [])) == {}


def test_sides_are_not_guessed_for_other_queues():
    rounds = [a_round(plant_by="red-1")]

    assert ingest.attacking_teams(a_match(rounds, [], queue="swiftplay")) == {}


# ----------------------------------------------------------------------------
# Weapons
# ----------------------------------------------------------------------------

VANDAL = {"id": "vandal-id", "name": "Vandal", "type": "Weapon"}
HEADHUNTER = {"id": "856d9a7e-4b06-dc37-15dc-9d809c37cb90", "type": "Weapon"}


def test_a_weapon_is_labelled_by_name_then_weapons_toml_then_type():
    assert ingest.weapon_label(VANDAL) == ("Vandal", "Weapon")
    assert ingest.weapon_label(HEADHUNTER) == ("Headhunter", "Weapon")
    assert ingest.weapon_label({"id": "", "type": "Bomb"}) == ("Spike", "Bomb")
    assert ingest.weapon_label({"id": "x", "type": "Weapon"}) == (
        "Unknown weapon",
        "Weapon",
    )


def test_abilities_are_labelled_by_name_not_their_shared_slot_id():
    blade_storm = {"id": "Ultimate", "name": "Blade Storm", "type": "Ability"}
    showstopper = {"id": "Ultimate", "name": "Showstopper", "type": "Ability"}

    assert ingest.weapon_label(blade_storm)[0] == "Blade Storm"
    assert ingest.weapon_label(showstopper)[0] == "Showstopper"


def test_a_new_kind_of_kill_labels_itself_and_a_missing_one_is_unknown():
    assert ingest.weapon_label({"type": "Turret"}) == ("Turret", "Turret")
    assert ingest.weapon_label(None) == ("Unknown", "Unknown")


def test_weapon_kills_count_enemies_in_played_rounds_only():
    """The same kills round_facts counts, so the two always sum alike."""
    match = a_match(
        [a_round(), a_round(result="Surrendered")],
        [
            death(0, 1_000, "blue-1", "red-1", weapon=VANDAL),
            death(0, 2_000, "blue-1", "red-2", weapon=VANDAL),
            death(0, 3_000, "blue-1", "blue-2", weapon=VANDAL),
            death(0, 4_000, "red-1", "red-1", weapon={"type": "Fall"}),
            death(0, 5_000, "blue-2", "red-1", weapon=HEADHUNTER),
            death(1, 1_000, "blue-1", "red-1", weapon=VANDAL),
        ],
    )

    rows = {
        (r["puuid"], r["weapon"]): r["kills"] for r in ingest.weapon_kill_rows(match)
    }
    kills = {row["puuid"]: row["kills"] for row in players_in(match).values()}

    assert rows == {("blue-1", "Vandal"): 2, ("blue-2", "Headhunter"): 1}
    for puuid, count in kills.items():
        assert sum(n for (who, _), n in rows.items() if who == puuid) == count


def test_the_weapon_carried_is_recorded_and_a_missing_one_is_none():
    round_data = a_round()
    round_data["stats"][0]["economy"]["weapon"] = VANDAL
    round_data["stats"][1]["economy"]["weapon"] = None

    rows = players_in(a_match([round_data], []))

    assert rows[(0, "blue-1")]["weapon"] == "Vandal"
    assert rows[(0, "blue-2")]["weapon"] is None
    assert rows[(0, "red-1")]["weapon"] is None
