"""Tests for the values ingest.py works out itself, and for how it pages the API."""

import argparse

import pytest

import api
import db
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


# ----------------------------------------------------------------------------
# Paging an account's history, and where it stops
# ----------------------------------------------------------------------------


def history(count):
    """count matches, newest first, one hour apart, as the API pages them."""
    return [
        {
            "metadata": {
                "match_id": f"match-{position:02d}",
                "started_at": f"2026-09-{28 - position // 24:02d}T"
                f"{23 - position % 24:02d}:00:00.38Z",
            }
        }
        for position in range(count)
    ]


def store(conn, match):
    """Stand-in for save_match: only the row known_match_ids looks for."""
    db.insert_match(
        conn,
        {
            "match_id": match["metadata"]["match_id"],
            "map_id": "map-ascent",
            "queue_id": "competitive",
            "started_at": match["metadata"]["started_at"],
            "season": "e11a5",
        },
    )


@pytest.fixture
def feed(monkeypatch):
    """Serve a history through api.fetch_matches, counting the requests made."""
    served = {"matches": [], "requests": 0, "fail": False}

    def fetch_matches(puuid, api_key, start, size):
        served["requests"] += 1
        if served["fail"]:
            raise api.RequestFailed("unavailable")
        return served["matches"][start : start + size]

    monkeypatch.setattr(api, "fetch_matches", fetch_matches)
    monkeypatch.setattr(ingest, "save_match", store)
    return served


def stored_ids(conn):
    return {
        row["match_id"] for row in db.fetch_all(conn, "SELECT match_id FROM matches")
    }


def test_the_first_run_sweeps_everything_and_records_the_newest(conn, feed):
    feed["matches"] = history(25)

    ingest.ingest_account(conn, ME, "key", "me#tag")

    assert len(stored_ids(conn)) == 25
    assert feed["requests"] == 3
    assert db.synced_through(conn, ME) == feed["matches"][0]["metadata"]["started_at"]


def test_a_page_of_a_partners_games_does_not_stop_the_sweep(conn, feed, capsys):
    """The bug: 10 games shared with an account ingested first, then solo games behind them.

    The old rule stopped at the first page that was all stored, so the solo
    games were never fetched.
    """
    feed["matches"] = history(25)
    for match in feed["matches"][:10] + feed["matches"][20:]:
        store(conn, match)
    db.set_synced_through(conn, ME, feed["matches"][20]["metadata"]["started_at"])

    ingest.ingest_account(conn, ME, "key", "me#tag")

    assert len(stored_ids(conn)) == 25
    assert "caught up after 3 pages" in capsys.readouterr().out
    assert db.synced_through(conn, ME) == feed["matches"][0]["metadata"]["started_at"]


def test_a_caught_up_account_stops_after_one_page(conn, feed):
    feed["matches"] = history(25)
    for match in feed["matches"]:
        store(conn, match)
    db.set_synced_through(conn, ME, feed["matches"][0]["metadata"]["started_at"])

    ingest.ingest_account(conn, ME, "key", "me#tag")

    assert feed["requests"] == 1


def test_a_run_that_gives_up_leaves_synced_through_alone(conn, feed):
    """Otherwise the next run would stop before the pages this one never reached."""
    feed["matches"] = history(25)
    feed["fail"] = True

    ingest.ingest_account(conn, ME, "key", "me#tag")

    assert db.synced_through(conn, ME) is None


def test_a_run_stopped_by_the_page_cap_leaves_synced_through_alone(
    conn, feed, monkeypatch
):
    feed["matches"] = history(25)
    monkeypatch.setattr(ingest, "MAX_PAGES", 2)

    ingest.ingest_account(conn, ME, "key", "me#tag")

    assert len(stored_ids(conn)) == 20
    assert db.synced_through(conn, ME) is None


def test_synced_through_never_moves_back(conn, feed):
    """A full sweep of a window whose newest match is older keeps the later time."""
    feed["matches"] = history(5)
    later = "2026-10-01T00:00:00.1Z"
    db.set_synced_through(conn, ME, later)

    ingest.ingest_account(conn, ME, "key", "me#tag", full=True)

    assert db.synced_through(conn, ME) == later


def test_moments_compare_fractions_of_any_length():
    """As text, ".38Z" sorts after ".381Z"."""
    assert ingest.moment("2026-09-01T12:00:00.381Z") > ingest.moment(
        "2026-09-01T12:00:00.38Z"
    )


# ----------------------------------------------------------------------------
# Fetching single matches by id
# ----------------------------------------------------------------------------

MATCH_ID = "65edead3-8ddb-4dfe-a028-08578a52ae97"


@pytest.mark.parametrize(
    "text",
    [
        MATCH_ID,
        MATCH_ID.upper(),
        f"https://tracker.gg/valorant/match/{MATCH_ID}?handle=me%23tag",
    ],
    ids=["bare", "upper case", "tracker link"],
)
def test_a_match_id_is_read_from_an_id_or_a_link(text):
    assert ingest.match_id(text) == MATCH_ID


@pytest.mark.parametrize(
    "text", ["latest", f"{MATCH_ID}/{MATCH_ID.replace('6', '7')}", "../../v4/x"]
)
def test_anything_but_one_match_id_is_refused(text):
    with pytest.raises(ingest.argparse.ArgumentTypeError):
        ingest.match_id(text)


def full_match(match_id, puuid):
    """The fields ingest_matches and the stand-in save_match read."""
    return {
        "metadata": {
            "match_id": match_id,
            "started_at": "2026-09-01T12:00:00.38Z",
            "map": {"name": "Ascent"},
            "queue": {"id": "competitive", "name": "Competitive"},
        },
        "players": [{"puuid": puuid}],
    }


@pytest.fixture
def by_id(monkeypatch):
    """Serve matches by id through api.fetch_match; any other id is a 404."""
    served = {}
    requested = []

    def fetch_match(match_id, api_key):
        requested.append(match_id)
        if match_id not in served:
            raise api.MatchNotFound(f"Nothing was found at {match_id}")
        return served[match_id]

    monkeypatch.setattr(api, "fetch_match", fetch_match)
    monkeypatch.setattr(ingest, "save_match", store)
    return served, requested


def test_matches_by_id_are_stored_and_misses_counted(conn, by_id, capsys):
    served, _ = by_id
    served["match-a"] = full_match("match-a", ME)
    served["match-b"] = full_match("match-b", "puuid-stranger")

    failed = ingest.ingest_matches(conn, ["match-a", "match-b", "match-x"], "key")

    out, err = capsys.readouterr()
    assert failed == 1
    assert stored_ids(conn) == {"match-a", "match-b"}
    assert "match-a: stored, competitive on Ascent" in out
    assert "match-b: stored" in out and "no tracked account played it" in out
    assert "match-x: not stored" in err


def test_a_stored_match_is_not_fetched_again(conn, by_id):
    _, requested = by_id
    store(conn, full_match("match-a", ME))

    failed = ingest.ingest_matches(conn, ["match-a"], "key")

    assert failed == 0
    assert requested == []


def test_match_and_full_cannot_be_combined():
    with pytest.raises(SystemExit):
        ingest.parse_args(["--full", "--match", MATCH_ID])


# ----------------------------------------------------------------------------
# Exporting, and publishing, after a run
# ----------------------------------------------------------------------------


@pytest.fixture
def publishing(monkeypatch):
    """Record the export and any command run, instead of writing or publishing."""
    calls = {"exports": 0, "commands": [], "exit": 0}

    def export():
        calls["exports"] += 1
        return 0

    def run(command, cwd, check):
        calls["commands"].append((command, cwd))
        return ingest.subprocess.CompletedProcess(command, calls["exit"])

    monkeypatch.setattr(ingest.export_d1, "main", export)
    monkeypatch.setattr(ingest.subprocess, "run", run)
    return calls


def test_every_run_exports_and_only_publish_loads_it(publishing):
    assert ingest.export_and_publish(publish=False, failures=0)
    assert publishing["exports"] == 1
    assert publishing["commands"] == []

    assert ingest.export_and_publish(publish=True, failures=0)
    command, cwd = publishing["commands"][0]
    assert command[:5] == ("npx", "wrangler", "d1", "execute", "valstats")
    assert "--remote" in command
    assert cwd == ingest.config.OUT_PATH.parent


def test_a_run_with_a_failed_account_is_exported_but_not_published(publishing, capsys):
    """Quietly short figures on the public API are worse than slightly stale ones."""
    assert not ingest.export_and_publish(publish=True, failures=1)

    assert publishing["exports"] == 1
    assert publishing["commands"] == []
    assert "not publishing: 1 account failed" in capsys.readouterr().err


def test_a_failed_push_is_reported(publishing, capsys):
    publishing["exit"] = 1

    assert not ingest.export_and_publish(publish=True, failures=0)
    assert "wrangler exited 1" in capsys.readouterr().err


# ----------------------------------------------------------------------------
# Recording each run, for the dashboard's status page
# ----------------------------------------------------------------------------


@pytest.fixture
def one_account_run(conn, monkeypatch):
    """ingest.run with one configured account, no API and no export.

    Returns the dict ingest_account's stand-in reads: set "raise" to an
    exception to make the account fail.
    """
    behaviour = {"raise": None}

    def ingest_account(conn, puuid, api_key, label, full=False):
        if behaviour["raise"]:
            raise behaviour["raise"]
        store(conn, history(1)[0])
        return 1, 0

    monkeypatch.setattr(ingest.config, "load_api_key", lambda: "key")
    monkeypatch.setattr(ingest.config, "load_accounts", lambda path: [("me", "tag")])
    monkeypatch.setattr(ingest.resolve, "resolve_account", lambda *args: ME)
    monkeypatch.setattr(ingest, "ingest_account", ingest_account)
    monkeypatch.setattr(ingest, "export_and_publish", lambda publish, failures: True)
    return behaviour


def test_a_run_is_recorded_with_what_it_found(conn, one_account_run):
    status = ingest.run(argparse.Namespace(full=True, match=None, publish=False))

    (run,) = db.ingest_runs(conn)
    assert status == 0
    assert (run["mode"], run["new_matches"], run["failed_accounts"]) == ("full", 1, 0)
    assert run["finished_at"] >= run["started_at"]


def test_a_failed_account_is_recorded(conn, one_account_run):
    one_account_run["raise"] = api.RequestFailed("unavailable")

    status = ingest.run(argparse.Namespace(full=False, match=None, publish=False))

    (run,) = db.ingest_runs(conn)
    assert status == 1
    assert (run["mode"], run["failed_accounts"]) == ("sweep", 1)


def test_a_run_stopped_by_a_rejected_key_is_left_unfinished(conn, one_account_run):
    """The status page shows it as a run that did not finish."""
    one_account_run["raise"] = api.InvalidApiKey("rejected")

    with pytest.raises(SystemExit):
        ingest.run(argparse.Namespace(full=False, match=None, publish=False))

    (run,) = db.ingest_runs(conn)
    assert run["finished_at"] is None
