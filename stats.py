# Named once so the no-data branch below cannot drift from the normal one.
RATIOS = ("win_rate", "kd", "acs", "adr", "dd_delta", "kast", "hs_percent")


def _ratio(numerator, denominator):
    """Return the division, or None when the denominator is zero."""
    if not denominator:
        return None
    return numerator / denominator


def derive(totals):
    """Turn the raw sums into the numbers a person reads."""
    if not totals["matches"]:
        return {"matches": totals["matches"], **{key: None for key in RATIOS}}

    shots = totals["headshots"] + totals["bodyshots"] + totals["legshots"]

    return {
        "matches": totals["matches"],
        "win_rate": _ratio(100 * totals["wins"], totals["matches"]),
        "kd": _ratio(totals["kills"], totals["deaths"]),
        "acs": _ratio(totals["score"], totals["rounds"]),
        "adr": _ratio(totals["damage"], totals["rounds"]),
        # Damage delta per round: dealt minus received, so it can go negative.
        "dd_delta": _ratio(
            totals["damage"] - totals["damage_received"], totals["rounds"]
        ),
        "kast": _ratio(100 * totals["kast_rounds"], totals["rounds"]),
        "hs_percent": _ratio(100 * totals["headshots"], shots),
    }


SIDE_RATIOS = ("round_win_rate", "kd", "acs", "adr", "dd_delta", "kast", "hs_percent")


def derive_side(totals):
    """Turn one side's round totals from db.side_stats into rates.

    Every rate is per round, since a side is a set of rounds rather than of
    matches.
    """
    if not totals["rounds"]:
        return {"rounds": totals["rounds"], **{key: None for key in SIDE_RATIOS}}

    shots = totals["headshots"] + totals["bodyshots"] + totals["legshots"]
    rounds = totals["rounds"]
    return {
        "rounds": rounds,
        "round_win_rate": _ratio(100 * totals["rounds_won"], rounds),
        "kd": _ratio(totals["kills"], totals["deaths"]),
        "acs": _ratio(totals["score"], rounds),
        "adr": _ratio(totals["damage"], rounds),
        "dd_delta": _ratio(totals["damage"] - totals["damage_received"], rounds),
        "kast": _ratio(100 * totals["kast_rounds"], rounds),
        "hs_percent": _ratio(100 * totals["headshots"], shots),
    }


WEAPON_RATIOS = ("kill_share", "round_win_rate", "kpr", "adr")


def derive_weapon(totals, all_kills):
    """Turn one weapon's row from db.weapon_stats into rates.

    kill_share is this weapon's part of all_kills, the kills of every weapon
    in the same selection. The rest are per round carried, and None for
    anything never carried, such as an ability.
    """
    rounds = totals["rounds"]
    return {
        "kill_share": _ratio(100 * totals["kills"], all_kills),
        "round_win_rate": _ratio(100 * totals["rounds_won"], rounds),
        "kpr": _ratio(totals["round_kills"], rounds),
        "adr": _ratio(totals["damage"], rounds),
    }


# An agent's best map needs this many matches on it, so a 2-0 map cannot
# outrank one played forty times.
BEST_MAP_MIN_MATCHES = 5


def best_map(rows, min_matches=BEST_MAP_MIN_MATCHES):
    """Return the name of the best map among one agent's rows, or None.

    rows are that agent's rows from db.agent_map_stats. Best is the highest
    win rate among maps with at least min_matches matches; a tie goes to the
    map played more, then the higher K/D. None when no map has enough matches.
    """
    eligible = [row for row in rows if row["matches"] >= min_matches]
    if not eligible:
        return None

    def strength(row):
        derived = derive(row)
        # No deaths leaves K/D undefined; it ranks above any real one.
        kd = derived["kd"] if derived["kd"] is not None else float("inf")
        return (derived["win_rate"], row["matches"], kd)

    return max(eligible, key=strength)["map"]
