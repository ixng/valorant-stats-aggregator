import argparse
import collections
import functools
import json
import pathlib
import re
import subprocess
import sys
import uuid
import zlib
from datetime import datetime

import api
import config
import db
import export_d1
import resolve

MAX_CONSECUTIVE_PAGE_FAILURES = 3
# A backstop, not a limit anyone should reach: the largest account's whole
# window was 466 matches, so 50 pages of 10 left almost no room.
MAX_PAGES = 100
SIZE = 10


# ----------------------------------------------------------------------------
# Values the API does not provide
# ----------------------------------------------------------------------------


def first_bloods(match):
    """Return a Counter mapping each killer's puuid to their first bloods in this match.

    The first blood of a round is its kill with the lowest time_in_round_in_ms.
    Two kills at the same millisecond go to the one listed first, which is how
    the API's own rounds[].first_blood resolves them.

    Picked by time rather than by taking the first kill listed. The API lists
    kills in time order in every archived round, so today both give the same
    answer, but only the time is what a first blood means.

    Reconstructed rather than read from rounds[].first_blood, because the API
    only fills that in for matches from September 2026 on. Checked against it
    on every round where it is filled in: 3,091 competitive rounds, all agreeing.
    """

    earliest = {}

    for position, kill in enumerate(match["kills"]):
        candidate = (kill["time_in_round_in_ms"], position, kill["killer"]["puuid"])
        current = earliest.get(kill["round"])
        if current is None or candidate < current:
            earliest[kill["round"]] = candidate

    return collections.Counter(killer for _, _, killer in earliest.values())


def queue_id(match_data):
    queue = match_data["queue"]
    return "custom" if queue["name"] == "Custom Game" else queue["id"]


# A death is traded when a teammate kills the killer within this long. Riot
# does not publish a value; 3 seconds is the common convention, and it is one
# constant so that a different window is one change and one rebuild.
TRADE_WINDOW_MS = 3000

# The API lists the rounds a surrender forfeited as extra rounds with this
# result. They were never played, and the teams' own round counts leave them
# out, so they are left out here too: counted, every player would "survive"
# them and gain free KAST.
SURRENDERED = "Surrendered"

# Queues played over two halves of 12 rounds. Sides swap after round 12, and
# overtime alternates every round starting with the first-half attackers.
# Checked on all 493 stored competitive matches: every plant and every
# winning_team_role the API gives agrees with this rule.
HALVES_OF_TWELVE = ("competitive", "unrated")


def played_rounds(match):
    """Yield (round_number, round) for every round actually played."""
    for number, round_data in enumerate(match["rounds"]):
        if round_data["result"] != SURRENDERED:
            yield number, round_data


def attacking_teams(match):
    """Return {round_number: team_id} of the attacking team, or {} if unknown.

    The API's own winning_team_role is missing on most rounds before late 2026,
    so the side is inferred: whoever planted was attacking, and the swap rule
    in HALVES_OF_TWELVE gives every other round from that. Every plant and
    every winning_team_role is used as evidence, and if they disagree, or none
    exists, or the queue is not played in halves of twelve, the answer is {}
    rather than a guess.
    """
    if queue_id(match["metadata"]) not in HALVES_OF_TWELVE:
        return {}

    team_of = {player["puuid"]: player["team_id"] for player in match["players"]}
    teams = [team["team_id"] for team in match["teams"]]
    if len(teams) != 2:
        return {}

    def other(team):
        return teams[1] if team == teams[0] else teams[0]

    def first_half_side(number):
        """0 when the first-half attackers attack this round, 1 when they defend."""
        if number < 12:
            return 0
        if number < 24:
            return 1
        return (number - 24) % 2

    first_half_attackers = set()
    for number, round_data in played_rounds(match):
        attackers = []
        if round_data["plant"]:
            attackers.append(team_of[round_data["plant"]["player"]["puuid"]])
        role = round_data.get("winning_team_role")
        if role == "Attacker":
            attackers.append(round_data["winning_team"])
        elif role == "Defender":
            attackers.append(other(round_data["winning_team"]))
        for team in attackers:
            first_half_attackers.add(
                team if first_half_side(number) == 0 else other(team)
            )

    if len(first_half_attackers) != 1:
        return {}
    (first,) = first_half_attackers
    return {
        number: first if first_half_side(number) == 0 else other(first)
        for number, _ in played_rounds(match)
    }


def traded(puuid, killed_at, kills, team_of):
    """True if a teammate killed this player's killer within TRADE_WINDOW_MS.

    killed_at maps each victim in the round to (time of death, killer).
    """
    if puuid not in killed_at:
        return False
    died_at, killer = killed_at[puuid]
    return any(
        kill["victim"]["puuid"] == killer
        and team_of.get(kill["killer"]["puuid"]) == team_of[puuid]
        and died_at <= kill["time_in_round_in_ms"] <= died_at + TRADE_WINDOW_MS
        for kill in kills
    )


# Labels for a weapon with no name from the API and none in weapons.toml, by
# the type the API gives it. The spike, falling and the knife never have a
# name. A type not listed here labels itself, so a new kind of kill is still
# counted under its own heading.
UNNAMED_WEAPONS = {
    "Bomb": "Spike",
    "Fall": "Fall",
    "Melee": "Melee",
    "Weapon": "Unknown weapon",
    "Ability": "Unknown ability",
}
UNKNOWN = "Unknown"


@functools.cache
def weapon_names():
    """The names weapons.toml gives nameless weapon ids, read once per process."""
    return config.load_weapons(config.WEAPON_PATH)


def weapon_label(weapon):
    """Return (label, type) for a kill's or a round's weapon object.

    The API's name when it gives one, then weapons.toml's name for the id, then
    a label for the type. Never the id itself: abilities share their slot's id,
    so "Ultimate" would merge Blade Storm with every other ultimate.
    """
    weapon = weapon or {}
    kind = weapon.get("type") or UNKNOWN
    name = weapon.get("name") or weapon_names().get(weapon.get("id"))
    if name:
        return name, kind
    return UNNAMED_WEAPONS.get(kind, kind), kind


def held_weapon(economy):
    """The label of the weapon a player carried in a round, or None if not recorded.

    The API leaves it out for 3% of player-rounds, mostly outside competitive,
    and a missing weapon is not a weapon called Unknown.
    """
    weapon = (economy or {}).get("weapon")
    return weapon_label(weapon)[0] if weapon else None


def weapon_kill_rows(match):
    """Return one row per player per weapon of the enemies they killed with it.

    The same kills round_facts counts: enemies only, in rounds actually played,
    so each player-match's rows sum to their kills there.
    """
    match_id = match["metadata"]["match_id"]
    team_of = {player["puuid"]: player["team_id"] for player in match["players"]}
    played = {number for number, _ in played_rounds(match)}

    kills = collections.Counter()
    kinds = {}
    for kill in match["kills"]:
        killer = kill["killer"]["puuid"]
        victim = kill["victim"]["puuid"]
        if (
            kill["round"] not in played
            or killer not in team_of
            or team_of[killer] == team_of.get(victim)
        ):
            continue
        label, kind = weapon_label(kill.get("weapon"))
        kills[(killer, label)] += 1
        kinds.setdefault(label, kind)

    return [
        {
            "match_id": match_id,
            "puuid": puuid,
            "weapon": label,
            "weapon_type": kinds[label],
            "kills": count,
        }
        for (puuid, label), count in kills.items()
    ]


def round_facts(match):
    """Return (round rows, round-performance rows) for one match.

    Per player per round: kills, deaths and assists from the kill events,
    damage from the damage events counting enemies only, whether the player
    survived or was traded, the KAST flag those make, whether the player
    killed the whole enemy team, and the weapon they carried. Surrendered
    rounds are skipped.

    Kills count enemies only. The round stats' own kills figure also counts
    a player killing themselves, and the API's match total does not: enemy kill
    events reproduce the match total for all 4,930 competitive player-matches.

    Deaths count every death event, revives included, since a player who died
    did not survive the round whatever happened after. The API's match total
    agrees in 95.8% of player-matches and is one short in the rest, mostly a
    death in the final round. K/D keeps reading the API's total.
    """
    match_id = match["metadata"]["match_id"]
    team_of = {player["puuid"]: player["team_id"] for player in match["players"]}
    team_size = collections.Counter(team_of.values())
    attackers = attacking_teams(match)

    kills_by_round = collections.defaultdict(list)
    for kill in match["kills"]:
        kills_by_round[kill["round"]].append(kill)

    rounds, players = [], []
    for number, round_data in played_rounds(match):
        kills = kills_by_round[number]
        plant = round_data["plant"]
        rounds.append(
            {
                "match_id": match_id,
                "round_number": number,
                "winning_team": round_data["winning_team"] or None,
                "result": round_data["result"] or None,
                "ceremony": round_data["ceremony"] or None,
                "attacking_team": attackers.get(number),
                "planted": int(plant is not None),
                "plant_site": plant["site"] if plant else None,
                "defused": int(round_data["defuse"] is not None),
            }
        )

        deaths = collections.Counter()
        enemy_kills = collections.Counter()
        assists = collections.Counter()
        victims = collections.defaultdict(set)
        killed_at = {}
        for kill in kills:
            killer = kill["killer"]["puuid"]
            victim = kill["victim"]["puuid"]
            deaths[victim] += 1
            if team_of.get(killer) != team_of.get(victim):
                enemy_kills[killer] += 1
                victims[killer].add(victim)
            killed_at.setdefault(victim, (kill["time_in_round_in_ms"], killer))
            for assistant in kill["assistants"]:
                assists[assistant["puuid"]] += 1

        dealt = collections.Counter()
        received = collections.Counter()
        for entry in round_data["stats"]:
            dealer = entry["player"]["puuid"]
            for event in entry["damage_events"]:
                target = event["player"]["puuid"]
                if team_of.get(target) != team_of.get(dealer):
                    dealt[dealer] += event["damage"]
                    received[target] += event["damage"]

        for entry in round_data["stats"]:
            puuid = entry["player"]["puuid"]
            stats = entry["stats"]
            survived = deaths[puuid] == 0
            was_traded = traded(puuid, killed_at, kills, team_of)
            enemies = sum(n for team, n in team_size.items() if team != team_of[puuid])
            players.append(
                {
                    "match_id": match_id,
                    "round_number": number,
                    "puuid": puuid,
                    "score": stats["score"],
                    "kills": enemy_kills[puuid],
                    "deaths": deaths[puuid],
                    "assists": assists[puuid],
                    "headshots": stats["headshots"],
                    "bodyshots": stats["bodyshots"],
                    "legshots": stats["legshots"],
                    "damage_enemy": dealt[puuid],
                    "damage_received_enemy": received[puuid],
                    "survived": int(survived),
                    "traded": int(was_traded),
                    "kast": int(
                        enemy_kills[puuid] > 0
                        or assists[puuid] > 0
                        or survived
                        or was_traded
                    ),
                    "ace": int(enemies > 1 and len(victims[puuid]) == enemies),
                    "loadout_value": (entry.get("economy") or {}).get("loadout_value"),
                    "weapon": held_weapon(entry.get("economy")),
                    "was_afk": int(bool(entry.get("was_afk"))),
                }
            )

    return rounds, players


def round_sums(match, round_players, rounds):
    """Return {puuid: per-match sums of the round facts} for performance_rows.

    Flawless rounds are counted per player: rounds their team won without
    losing anyone, worked out from deaths rather than the API's ceremony, which
    names only one ceremony per round and so hides a flawless that was also a
    team ace.
    """
    team_of = {player["puuid"]: player["team_id"] for player in match["players"]}
    team_deaths = collections.Counter()
    for row in round_players:
        team_deaths[(row["round_number"], team_of[row["puuid"]])] += row["deaths"]
    winners = {row["round_number"]: row["winning_team"] for row in rounds}

    sums = collections.defaultdict(collections.Counter)
    for row in round_players:
        total = sums[row["puuid"]]
        total["damage_enemy"] += row["damage_enemy"]
        total["damage_received_enemy"] += row["damage_received_enemy"]
        total["kast_rounds"] += row["kast"]
        total["aces"] += row["ace"]
        team = team_of[row["puuid"]]
        won = winners[row["round_number"]] == team
        flawless = won and team_deaths[(row["round_number"], team)] == 0
        total["flawless_rounds"] += int(flawless)
    return sums


# ----------------------------------------------------------------------------
# One match into rows, one function per table
# ----------------------------------------------------------------------------


def map_row(match):
    meta_data = match["metadata"]
    map_data = meta_data["map"]
    return {"map_id": map_data["id"], "name": map_data["name"], "is_standard_map": 0}


def queue_row(match):
    meta_data = match["metadata"]
    queue_data = meta_data["queue"]
    name = queue_data["name"]
    mode_type = queue_data["mode_type"]
    queue = {
        "queue_id": queue_id(meta_data),
        "name": name if name is not None else mode_type,
        "mode_type": mode_type,
    }
    return queue


def agent_rows(match):
    players_data = match["players"]
    agents = []

    for player in players_data:
        agent_data = player["agent"]
        agent = {"agent_id": agent_data["id"], "name": agent_data["name"]}
        if agent not in agents:
            agents.append(agent)

    return agents


def tier_rows(match):
    tiers = []

    for player in match["players"]:
        tier = {"tier_id": player["tier"]["id"], "name": player["tier"]["name"]}
        if tier not in tiers:
            tiers.append(tier)

    return tiers


def match_row(match):
    match_data = match["metadata"]
    row = {
        "match_id": match_data["match_id"],
        "map_id": match_data["map"]["id"],
        "queue_id": queue_id(match_data),
        "started_at": match_data["started_at"],
        "season": match_data["season"]["short"],
    }

    return row


def archive_row(match):
    match_data = match["metadata"]
    blob = zlib.compress(json.dumps(match, separators=(",", ":")).encode())
    row = {
        "match_id": match_data["match_id"],
        "raw": blob,
    }
    return row


def team_rows(match):

    match_id = match["metadata"]["match_id"]
    teams = match["teams"]
    list_of_teams = []

    for team in teams:
        rounds = team["rounds"]
        row = {
            "match_id": match_id,
            "team_id": team["team_id"],
            "rounds_won": rounds["won"],
            "rounds_lost": rounds["lost"],
            "won": int(team["won"]),
        }
        list_of_teams.append(row)

    return list_of_teams


def performance_rows(match):

    match_id = match["metadata"]["match_id"]
    players = match["players"]
    list_of_players = []
    all_first_bloods = first_bloods(match)
    rounds, round_players = round_facts(match)
    sums = round_sums(match, round_players, rounds)

    for player in players:
        puuid = player["puuid"]
        stats = player["stats"]
        first_blood_count = all_first_bloods.get(puuid, 0)
        row = {
            "match_id": match_id,
            "puuid": puuid,
            "team_id": player["team_id"],
            "agent_id": player["agent"]["id"],
            "score": stats["score"],
            "kills": stats["kills"],
            "deaths": stats["deaths"],
            "assists": stats["assists"],
            "first_bloods": first_blood_count,
            "headshots": stats["headshots"],
            "bodyshots": stats["bodyshots"],
            "legshots": stats["legshots"],
            "damage_dealt": stats["damage"]["dealt"],
            "damage_received": stats["damage"]["received"],
            "damage_enemy": sums[puuid]["damage_enemy"],
            "damage_received_enemy": sums[puuid]["damage_received_enemy"],
            "kast_rounds": sums[puuid]["kast_rounds"],
            "aces": sums[puuid]["aces"],
            "flawless_rounds": sums[puuid]["flawless_rounds"],
            "account_level": player["account_level"],
            "tier_id": player["tier"]["id"],
        }
        list_of_players.append(row)

    return list_of_players


# ----------------------------------------------------------------------------
# Writing a whole match
# ----------------------------------------------------------------------------


def save_match(conn, match):
    """Store one match across every table, in one transaction, parents first."""
    with db.atomic(conn):
        db.insert_map(conn, map_row(match))
        db.insert_queue(conn, queue_row(match))
        db.insert_agents(conn, agent_rows(match))
        db.insert_tiers(conn, tier_rows(match))
        db.insert_match(conn, match_row(match))
        db.insert_match_archive(conn, archive_row(match))
        db.insert_teams(conn, team_rows(match))
        db.insert_performances(conn, performance_rows(match))
        rounds, round_players = round_facts(match)
        db.insert_rounds(conn, rounds)
        db.insert_round_performances(conn, round_players)
        db.insert_weapon_kills(conn, weapon_kill_rows(match))


# ----------------------------------------------------------------------------
# Loading the saved archive pages
# ----------------------------------------------------------------------------


def load_archive(conn, directory):
    """Load every match in the saved archive pages into the database.

    Reads the raw API responses saved under `directory` and passes each match
    through save_match and makes no API calls as this is the only source for matches
    that have since aged out of the window the API serves.

    Returns (files_read, matches_saved).
    """
    files_read = 0
    matches_saved = 0

    for path in sorted(pathlib.Path(directory).glob("*.json")):
        try:
            doc = json.loads(path.read_text())
        except json.JSONDecodeError as e:
            print(f"skipped {path.name}: not valid JSON ({e})", file=sys.stderr)
            continue

        files_read += 1
        for match in doc.get("data") or []:
            save_match(conn, match)
            matches_saved += 1

    return files_read, matches_saved


# ----------------------------------------------------------------------------
# Fetching from the API
# ----------------------------------------------------------------------------


def moment(started_at):
    """Read a match's started_at as a datetime.

    The API trims the fraction of a second to 1-3 digits, so two of these
    texts in the same second do not compare correctly as text: ".38Z" sorts
    after ".381Z". As datetimes they do.
    """
    return datetime.fromisoformat(started_at)


def recover_page(conn, puuid, api_key, start, label):
    """Refetch one page's offsets one at a time, after the page as a whole failed.

    A page fails when a single match in it cannot be served, so fetching the offsets
    individually saves the others. The bad match cannot be recorded and skipped by id,
    because the request that would reveal its match_id is the one that fails, and its
    offset moves as new matches are played, so this runs afresh each time.

    Returns (saved, skipped, matches), matches being those it saved.
    """
    saved = 0
    skipped = 0
    matches = []

    for offset in range(start, start + SIZE):
        try:
            page = api.fetch_matches(puuid, api_key, offset, 1)
        except api.RequestFailed:
            print(f"{label}: no match recoverable at offset {offset}", file=sys.stderr)
            skipped += 1
            continue

        if not page:
            break

        save_match(conn, page[0])
        matches.append(page[0])
        saved += 1

    return saved, skipped, matches


def ingest_account(conn, puuid, api_key, label, full=False):
    """Fetch and store this account's matches that are not already stored.

    Pages from newest to oldest until a page comes back empty or short, up to
    MAX_PAGES as a backstop. Normally it also stops at the first page that is all
    stored and reaches back to the account's synced_through time: everything
    older was swept on an earlier run. Passing full keeps going to the end of
    the window instead.

    "All stored" alone is not enough. Accounts that queue together store each
    other's matches, so a page of games shared with an account ingested earlier
    is all stored while this account's solo games behind it are not. Stopping
    there is how 11 of one account's games went missing.

    synced_through is moved up to the newest match seen only when the run
    finishes: the window's end, or the stop above. A run that gives up or hits
    the page cap leaves it, so the next run looks again rather than skipping
    what this one never reached. With no time stored yet, the run sweeps the
    whole window.

    Returns (saved, skipped). AccountNotFound and InvalidApiKey propagate, since neither
    improves on the next page.
    """
    saved = 0
    skipped = 0
    consecutive_failures = 0
    finished = False
    synced = db.synced_through(conn, puuid)
    newest = None

    def note(matches):
        nonlocal newest
        for match in matches:
            started_at = match["metadata"]["started_at"]
            if newest is None or moment(started_at) > moment(newest):
                newest = started_at

    for page_num in range(MAX_PAGES):
        start = page_num * SIZE

        try:
            page = api.fetch_matches(puuid, api_key, start, SIZE)
        except api.RequestFailed as e:
            print(
                f"{label}: page at offset {start} failed ({e}); "
                "recovering it one match at a time",
                file=sys.stderr,
            )
            page_saved, page_skipped, recovered = recover_page(
                conn, puuid, api_key, start, label
            )
            saved += page_saved
            skipped += page_skipped
            note(recovered)

            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_PAGE_FAILURES:
                print(
                    f"{label}: giving up after {consecutive_failures} page failures in a row",
                    file=sys.stderr,
                )
                break
            continue

        consecutive_failures = 0
        if not page:
            finished = True
            break

        page_ids = [match["metadata"]["match_id"] for match in page]
        known = db.known_match_ids(conn, page_ids)

        for match in page:
            save_match(conn, match)
            saved += 1
        note(page)

        oldest = min(moment(match["metadata"]["started_at"]) for match in page)
        reached = synced is not None and oldest <= moment(synced)
        if len(known) == len(page) and reached and not full:
            pages = page_num + 1
            print(f"{label}: caught up after {pages} page{'s' if pages > 1 else ''}")
            finished = True
            break

        if len(page) < SIZE:
            finished = True
            break
    else:
        print(f"{label}: stopped at the {MAX_PAGES} page cap", file=sys.stderr)

    moved_on = newest is not None and (
        synced is None or moment(newest) > moment(synced)
    )
    if finished and moved_on:
        db.set_synced_through(conn, puuid, newest)

    return saved, skipped


def ingest_matches(conn, match_ids, api_key):
    """Fetch and store these matches by id, for games an account's list leaves out.

    The API's list for an account can skip matches it still serves by id, so
    this is how a game known only from elsewhere, such as Tracker.gg, is
    recovered. Stored exactly as a match from the list is, archive included,
    so a rebuild keeps it. Ids already stored are not fetched again.

    Returns how many could not be fetched.
    """
    tracked = {account["puuid"] for account in db.all_accounts(conn)}
    known = db.known_match_ids(conn, list(match_ids))
    failed = 0

    for match_id in match_ids:
        if match_id in known:
            print(f"{match_id}: already stored")
            continue
        try:
            match = api.fetch_match(match_id, api_key)
        except (api.MatchNotFound, api.RequestFailed) as e:
            print(f"{match_id}: not stored ({e})", file=sys.stderr)
            failed += 1
            continue

        save_match(conn, match)
        players = {player["puuid"] for player in match.get("players") or []}
        played = "" if players & tracked else ", though no tracked account played it"
        metadata = match["metadata"]
        print(
            f"{match_id}: stored, {queue_id(metadata)} on "
            f"{metadata['map']['name']}, {metadata['started_at']}{played}"
        )

    return failed


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------


# Loads the export into the published D1 database, run from worker/. -y answers
# wrangler's "the database will be unavailable while this runs" prompt.
PUBLISH_COMMAND = (
    "npx",
    "wrangler",
    "d1",
    "execute",
    "valstats",
    "--remote",
    "--file",
    "stats.sql",
    "-y",
)


def export_and_publish(publish, failures):
    """Write the D1 export, and with publish, load it into D1. Returns True if all went.

    The export is written after every run: it is local and takes a fraction of
    a second, so the file on disk is never older than the database. Publishing
    changes the public API, so it is asked for with --publish, and is refused
    after a run in which any account failed: those figures would be quietly
    short, which is worse than slightly stale.
    """
    if export_d1.main() != 0:
        return False
    if not publish:
        return True
    if failures:
        print(
            f"not publishing: {failures} account{'s' if failures > 1 else ''} failed "
            "this run, so the export may be missing matches",
            file=sys.stderr,
        )
        return False

    try:
        result = subprocess.run(
            PUBLISH_COMMAND, cwd=config.OUT_PATH.parent, check=False
        )
    except FileNotFoundError:
        print("not published: npx was not found; is Node installed?", file=sys.stderr)
        return False
    if result.returncode != 0:
        print(
            f"publishing failed, wrangler exited {result.returncode}", file=sys.stderr
        )
        return False
    print("published to D1")
    return True


UUID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)


def match_id(text):
    """argparse type: a match id, or a link containing one, such as a Tracker.gg match page.

    Only a well-formed UUID is accepted, so nothing else from the command line
    reaches the request path.
    """
    found = UUID_PATTERN.findall(text)
    if len(found) != 1:
        raise argparse.ArgumentTypeError(f"no single match id in {text!r}")
    return str(uuid.UUID(found[0]))


DESCRIPTION = "Fetch Valorant matches for every configured account and store them."


def add_arguments(parser):
    """Add ingest's options to parser, for manage.py ingest and for parse_args."""
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--full",
        action="store_true",
        help="sweep each account's whole window instead of stopping at matches already stored",
    )
    mode.add_argument(
        "--match",
        action="append",
        type=match_id,
        metavar="ID",
        help="fetch only this match, by id or by a link containing it such as its "
        "Tracker.gg page; repeat for several. For games an account's list leaves out",
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="after writing the export, load it into the published D1 database; "
        "skipped if any account failed",
    )


def parse_args(argv=None):
    """Read a command line. Returns the parsed arguments."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    add_arguments(parser)
    return parser.parse_args(argv)


def main(argv=None):
    """Parse argv and run. Returns the exit status run returns."""
    return run(parse_args(argv))


def run(args):
    """Resolve and ingest every account in the config.

    Reports fetched, new and unavailable counts per account, keeps going when one
    account fails, and returns 1 if any did so the caller can exit non-zero.
    Records the run in ingest_runs, for the dashboard's status page; a run that
    stops early, such as on a rejected key, is left without a finish time.
    With --match, fetches only those matches instead, and returns 1 if any
    could not be stored. Either way it then writes the D1 export, and with
    --publish loads it, returning 1 if either step did not happen.
    """
    api_key = config.load_api_key()
    accounts = config.load_accounts(config.CONFIG_PATH)
    conn = db.connect()
    failures = 0
    total_matches = 0
    started_at = db.utc_now()
    mode = "match" if args.match else "full" if args.full else "sweep"
    db.start_ingest_run(conn, started_at, mode)
    db.prefill_maps(conn, config.load_maps(config.MAP_PATH))
    agents = config.load_agents(config.AGENT_PATH)

    if args.match:
        try:
            before = db.fetch_value(conn, "SELECT COUNT(*) FROM matches")
            failures = ingest_matches(conn, args.match, api_key)
            total_matches = (
                db.fetch_value(conn, "SELECT COUNT(*) FROM matches") - before
            )
        except api.InvalidApiKey as e:
            print(f" ERROR: {e}", file=sys.stderr)
            sys.exit(1)
        accounts = []

    for name, tag in accounts:
        label = f"{name}#{tag}"
        try:
            puuid = resolve.resolve_account(conn, name, tag, api_key)
            before = db.fetch_value(conn, "SELECT COUNT(*) FROM matches")
            fetched, skipped = ingest_account(
                conn, puuid, api_key, label, full=args.full
            )
            after = db.fetch_value(conn, "SELECT COUNT(*) FROM matches")
            summary = f"{label}: {fetched} matches fetched, {after - before} new"
            if skipped:
                summary += f", {skipped} unavailable"
            print(summary)
            total_matches += after - before

        except (api.AccountNotFound, api.RequestFailed) as e:
            print(f" ERROR: {name}#{tag}: {e}", file=sys.stderr)
            failures += 1
        except api.InvalidApiKey as e:
            print(f" ERROR: {e}", file=sys.stderr)
            sys.exit(1)

    if not args.match:
        mode = "full sweep" if args.full else "stopping at stored matches"
        print(f"{total_matches} new matches across {len(accounts)} accounts ({mode})")
    db.set_agent_roles(conn, agents)
    db.refresh_statistics(conn)
    for agent in db.agents_without_role(conn):
        print(
            f"{agent} has no role in {config.AGENT_PATH.name}, "
            "so --split role counts their matches as Unknown",
            file=sys.stderr,
        )
    db.finish_ingest_run(conn, started_at, db.utc_now(), total_matches, failures)

    exported = export_and_publish(args.publish, failures)
    if failures > 0 or not exported:
        return 1
    return 0
