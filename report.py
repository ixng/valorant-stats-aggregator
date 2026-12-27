import argparse  # package that reads the command line for me
import sys  # used for sys.exit so the scripts exit code reflects success or failure (0 success, 1 failure)

import db  # to get the match counts and headline stats
import stats  # turns the headline stats into rates such as acs, adr, winrate etc

# I want to make a file i can call as a script in the command line that will formatt and show the stats for each player


# ----------------------------------------------------------------------------
# Formatting
# ----------------------------------------------------------------------------

# One place for the widths, so the heading and the rows cannot drift apart.
LABEL_WIDTH = 18


def heading(first_column):
    """Return the column headings for a table whose first column has this name."""
    return (
        f"{first_column:{LABEL_WIDTH}} "
        f"{'matches':>7} "
        f"{'wins':>5} "
        f"{'win%':>6} "
        f"{'k/d':>5} "
        f"{'acs':>6} "
        f"{'adr':>6} "
        f"{'ddΔ':>6} "
        f"{'kast%':>6} "
        f"{'hs%':>5} "
        f"{'aces':>4} "
        f"{'flaw':>4}"
    )


def _cell(value, width, places):
    """Format one numeric cell, or a right-aligned dash when the value is None."""
    if value is None:
        return f"{'-':>{width}}"
    # Adding 0.0 turns -0.0 into 0.0, so a delta that rounds to nothing is not
    # printed with a minus sign.
    return f"{round(value, places) + 0.0:>{width}.{places}f}"


def format_row(label, totals):
    """Return one line of output for one row of raw totals.

    Rounding happens here and nowhere else, which is why derive keeps full
    precision.
    """
    if not totals["matches"]:
        return f"{label:{LABEL_WIDTH}} {'no matches':>7}"

    derived = stats.derive(totals)
    return (
        f"{label:{LABEL_WIDTH}} "
        f"{totals['matches']:>7} "
        f"{totals['wins']:>5} "
        f"{_cell(derived['win_rate'], 6, 1)} "
        f"{_cell(derived['kd'], 5, 2)} "
        f"{_cell(derived['acs'], 6, 1)} "
        f"{_cell(derived['adr'], 6, 1)} "
        f"{_cell(derived['dd_delta'], 6, 1)} "
        f"{_cell(derived['kast'], 6, 1)} "
        f"{_cell(derived['hs_percent'], 5, 1)} "
        f"{totals['aces']:>4} "
        f"{totals['flawless_rounds']:>4}"
    )


SIDE_HEADING = (
    f"{'side':{LABEL_WIDTH}} "
    f"{'rounds':>7} "
    f"{'won':>5} "
    f"{'rnd%':>6} "
    f"{'k/d':>5} "
    f"{'acs':>6} "
    f"{'adr':>6} "
    f"{'ddΔ':>6} "
    f"{'kast%':>6} "
    f"{'hs%':>5}"
)


def format_side(totals):
    """Return one line for one side's round totals from db.side_stats."""
    derived = stats.derive_side(totals)
    return (
        f"{totals['side']:{LABEL_WIDTH}} "
        f"{totals['rounds']:>7} "
        f"{totals['rounds_won']:>5} "
        f"{_cell(derived['round_win_rate'], 6, 1)} "
        f"{_cell(derived['kd'], 5, 2)} "
        f"{_cell(derived['acs'], 6, 1)} "
        f"{_cell(derived['adr'], 6, 1)} "
        f"{_cell(derived['dd_delta'], 6, 1)} "
        f"{_cell(derived['kast'], 6, 1)} "
        f"{_cell(derived['hs_percent'], 5, 1)}"
    )


WEAPON_HEADING = (
    f"{'weapon':{LABEL_WIDTH}} "
    f"{'kills':>7} "
    f"{'kill%':>6} "
    f"{'rounds':>7} "
    f"{'rnd%':>6} "
    f"{'kpr':>5} "
    f"{'adr':>6}"
)


def format_weapon(totals, all_kills):
    """Return one line for one weapon's row from db.weapon_stats."""
    derived = stats.derive_weapon(totals, all_kills)
    return (
        f"{totals['weapon']:{LABEL_WIDTH}} "
        f"{totals['kills']:>7} "
        f"{_cell(derived['kill_share'], 6, 1)} "
        f"{totals['rounds']:>7} "
        f"{_cell(derived['round_win_rate'], 6, 1)} "
        f"{_cell(derived['kpr'], 5, 2)} "
        f"{_cell(derived['adr'], 6, 1)}"
    )


def format_standing(label, standing):
    """Return one line of rank, peak rank and level, with dashes for anything missing."""
    return (
        f"{label:{LABEL_WIDTH}} "
        f"{standing['current_tier'] or '-':>13} "
        f"{standing['peak_tier'] or '-':>13} "
        f"{'-' if standing['level'] is None else standing['level']:>5}"
    )


SERIES_HEADING = (
    f"{'played (UTC)':16} "
    f"{'account':{LABEL_WIDTH}} "
    f"{'agent':10} "
    f"{'map':10} "
    f"{'result':>7} "
    f"{'k/d/a':>9} "
    f"{'k/d':>5} "
    f"{'acs':>6} "
    f"{'adr':>6} "
    f"{'hs%':>5}"
)


def format_appearance(row):
    """Return one line for one appearance from db.match_series."""
    derived = stats.derive(row)
    if row["wins"]:
        outcome = "W"
    elif row["team_rounds_won"] == row["team_rounds_lost"]:
        outcome = "D"
    else:
        outcome = "L"
    result = f"{outcome} {row['team_rounds_won']}-{row['team_rounds_lost']}"
    line = f"{row['kills']}/{row['deaths']}/{row['assists']}"
    return (
        f"{row['started_at'][:16].replace('T', ' '):16} "
        f"{row['name'] + '#' + row['tag']:{LABEL_WIDTH}} "
        f"{row['agent']:10} "
        f"{row['map']:10} "
        f"{result:>7} "
        f"{line:>9} "
        f"{_cell(derived['kd'], 5, 2)} "
        f"{_cell(derived['acs'], 6, 1)} "
        f"{_cell(derived['adr'], 6, 1)} "
        f"{_cell(derived['hs_percent'], 5, 1)}"
    )


BLOCKS = "▁▂▃▄▅▆▇█"


def sparkline(values):
    """Return one block per value, scaled from the lowest value to the highest.

    None, a match with no shots, is a space. Equal values all get the middle
    block, since there is no spread to show.
    """
    known = [value for value in values if value is not None]
    low, high = (min(known), max(known)) if known else (0, 0)

    def block(value):
        if value is None:
            return " "
        if high == low:
            return BLOCKS[len(BLOCKS) // 2]
        return BLOCKS[round((value - low) / (high - low) * (len(BLOCKS) - 1))]

    return "".join(block(value) for value in values)


def describe_range(start, end):
    """Return the time range in words, from bounds as db.time_bound gives them."""

    def short(bound):
        return bound.removesuffix("T00:00:00").replace("T", " ")

    if start and end:
        return f"from {short(start)} to before {short(end)} UTC"
    if start:
        return f"from {short(start)} UTC"
    if end:
        return f"before {short(end)} UTC"
    return "any date"


def positive(text):
    """argparse type for a count that must be at least 1."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


DESCRIPTION = (
    "Print the stats already stored by manage.py ingest. Reads the local "
    "database only and makes no API calls."
)


def add_arguments(parser):
    """Add report's options to parser, for manage.py report and for parse_args."""
    view = parser.add_mutually_exclusive_group()
    view.add_argument(
        "--split",
        choices=sorted(db.SPLITS) + ["agent-map", "side", "weapon"],
        help="break the totals down by agent, role, map, month or act, by each "
        "agent's maps, by attack and defence, or by weapon",
    )
    view.add_argument(
        "--recent",
        type=positive,
        metavar="N",
        help="list the N most recent matches one by one, with a line of hs%% "
        "over them",
    )
    parser.add_argument(
        "--account",
        action="append",
        help='an account as "name#tag"; repeat it to combine any subset, '
        "or omit it to combine all of them",
    )
    parser.add_argument(
        "--queue",
        default="competitive",
        help="queue to report on (default: competitive)",
    )
    parser.add_argument(
        "--season",
        help='one act, such as "e11a5", or "latest" for the most recent; '
        "omit to combine every act",
    )
    parser.add_argument(
        "--start",
        help="only matches from this UTC date or time on, such as 2026-09-01 "
        "or 2026-09-01T18:00",
    )
    parser.add_argument(
        "--end",
        help="only matches before this UTC date or time; --end 2026-10-01 "
        "keeps all of 30 September",
    )


def parse_args(argv=None):
    """Read a command line. Returns the parsed arguments."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    add_arguments(parser)
    return parser.parse_args(argv)


# ----------------------------------------------------------------------------
# Tables
# ----------------------------------------------------------------------------


# Every table below takes filters: the queue_id, season, start and end the
# db queries share, as keywords.


def print_headline(conn, accounts, filters):
    """Print one row per account, with a combined row first when there is more than one.

    The combined row covers exactly the accounts listed, which may be a subset.
    """
    print(heading("account"))
    puuids = [account["puuid"] for account in accounts]
    if len(accounts) > 1:
        totals = db.headline_stats(conn, puuids, **filters)
        print(format_row("combined", totals))
    for account in accounts:
        label = f"{account['name']}#{account['tag']}"
        totals = db.headline_stats(conn, [account["puuid"]], **filters)
        print(format_row(label, totals))


def print_standings(conn, accounts, filters):
    """Print each account's rank, peak rank and level. Ranks are always competitive."""
    print(f"{'account':{LABEL_WIDTH}} {'rank':>13} {'peak':>13} {'level':>5}")
    puuids = [account["puuid"] for account in accounts]
    dates = {key: filters[key] for key in ("season", "start", "end")}
    for standing in db.standings(conn, puuids, **dates):
        label = f"{standing['name']}#{standing['tag']}"
        print(format_standing(label, standing))


def print_split(conn, split, puuids, filters):
    """Print one row per value of the split: most played first, or oldest first for a trend."""
    rows = db.split_stats(conn, split, puuids, **filters)
    print(heading(split))
    for row in rows:
        print(format_row(row["split_value"], row))

    if split in ("agent", "role"):
        print()
        print(
            f"matches counts games in which that {split} was played, "
            "so these rows total more than the headline"
        )


def print_agent_maps(conn, puuids, filters):
    """Print each agent, most played first, with its maps under it and the best one starred."""
    agents = db.split_stats(conn, "agent", puuids, **filters)
    maps = {}
    for row in db.agent_map_stats(conn, puuids, **filters):
        maps.setdefault(row["agent"], []).append(row)

    print(heading("agent / map"))
    for agent in agents:
        print(format_row(agent["split_value"], agent))
        rows = maps.get(agent["split_value"], [])
        best = stats.best_map(rows)
        for row in rows:
            marker = "*" if row["map"] == best else " "
            print(format_row(f" {marker} {row['map']}", row))

    print()
    print(
        f"* marks each agent's best map: the highest win% among maps with at "
        f"least {stats.BEST_MAP_MIN_MATCHES}"
    )
    print("matches, ties going to more matches, then k/d. An agent with no such")
    print("map has none marked")


def print_recent(conn, puuids, filters, count):
    """Print the latest matches one by one, newest first, then hs% over them as a sparkline."""
    rows = db.match_series(conn, puuids, **filters, limit=count)
    if not rows:
        print("no matches")
        return

    print(SERIES_HEADING)
    for row in rows:
        print(format_appearance(row))

    oldest_first = [stats.derive(row)["hs_percent"] for row in reversed(rows)]
    known = [value for value in oldest_first if value is not None]
    print()
    print(f"hs% by match, oldest to newest: {sparkline(oldest_first)}")
    if known:
        print(f"from {min(known):.1f} ({BLOCKS[0]}) to {max(known):.1f} ({BLOCKS[-1]})")
    print("a match two chosen accounts played together is listed once for each")


def print_sides(conn, puuids, filters):
    """Print attack and defence. Every figure is per round, not per match."""
    print(SIDE_HEADING)
    for row in db.side_stats(conn, puuids, **filters):
        print(format_side(row))
    print()
    print("rounds a chosen account played count once each, so two of them in")
    print("one round count it twice, as rounds do in the headline")


def print_weapons(conn, puuids, filters):
    """Print kills per weapon, then how the rounds carrying each one went."""
    rows = db.weapon_stats(conn, puuids, **filters)
    all_kills = sum(row["kills"] for row in rows)
    print(WEAPON_HEADING)
    for row in rows:
        print(format_weapon(row, all_kills))
    print()
    print("kills and kill% are kills made with the weapon. rounds, rnd%, kpr and")
    print("adr cover the rounds it was carried in, counting every kill and all")
    print("damage in them, whichever weapon made them")


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------


def select_accounts(stored, wanted):
    """Return the stored accounts named in wanted, in the order given.

    wanted is a list of "name#tag" strings. Raises ValueError naming the first
    one that is malformed or not stored. A name given twice counts once, so a
    repeated --account cannot double an account's figures.
    """
    selected = []
    for text in wanted:
        name, separator, tag = text.partition("#")
        if not (separator and name and tag):
            raise ValueError(f'--account must be in "name#tag" form, got {text!r}')

        match = [a for a in stored if a["name"] == name and a["tag"] == tag]
        if not match:
            raise ValueError(f"{name}#{tag} is not stored in the database")
        if match[0] not in selected:
            selected.append(match[0])
    return selected


def main(argv=None):
    """Parse argv and run. Returns the exit status run returns."""
    return run(parse_args(argv))


def run(args):
    """Print the stored stats for the configured accounts.

    Returns 0 once something was printed, or 1 if an --account named an
    account that is not stored, --season named an act with no stored matches,
    or --start and --end are not dates or not in order.
    """
    try:
        start, end = db.time_bound(args.start), db.time_bound(args.end)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    if start and end and start >= end:
        print("--start must be before --end", file=sys.stderr)
        return 1

    conn = db.connect()
    stored = db.all_accounts(conn)
    accounts = stored
    # None, not every PUUID listed, when nothing was chosen: the same
    # meaning headline_stats gives it, and one fewer clause to build.
    puuids = None

    if args.account:
        try:
            accounts = select_accounts(stored, args.account)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        puuids = [account["puuid"] for account in accounts]

    season = args.season
    known = [row["season"] for row in db.seasons(conn, args.queue)]
    if season == "latest":
        if not known:
            print(f"no {args.queue} matches are stored", file=sys.stderr)
            return 1
        season = known[0]
    elif season is not None and season not in known:
        print(
            f"no {args.queue} matches stored for season {season!r}; "
            f"stored: {', '.join(known) or 'none'}",
            file=sys.stderr,
        )
        return 1

    chosen = f"{len(accounts)} of {len(stored)} accounts"
    print(
        f"{args.queue}, {season or 'every act'}, {describe_range(start, end)}, "
        f"{chosen}"
    )
    filters = {"queue_id": args.queue, "season": season, "start": start, "end": end}
    if args.recent:
        print_recent(conn, puuids, filters, args.recent)
    elif args.split == "side":
        print_sides(conn, puuids, filters)
    elif args.split == "weapon":
        print_weapons(conn, puuids, filters)
    elif args.split == "agent-map":
        print_agent_maps(conn, puuids, filters)
    elif args.split:
        print_split(conn, args.split, puuids, filters)
    else:
        print_headline(conn, accounts, filters)
        print()
        print_standings(conn, accounts, filters)
    return 0
