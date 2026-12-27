"""What each split of the dashboard shows, built from db and stats.

No SQL here and no arithmetic of its own: every figure comes from a db query
and a stats.derive function, the same ones report.py and the D1 export use, so
the three cannot disagree. Rounding is left to the templates, the one place
figures are shown.
"""

import db
import stats

from .filters import COMBINED, label

# Splits that are one row per value of db.SPLITS. month and act are the trends.
TABLE_SPLITS = ("agent", "role", "map", "month", "act")
TRENDS = ("month", "act")

# What a trend chart can plot, with the places it is rounded to: the same
# places the table beside it shows, so a chart cannot disagree with its table.
MEASURES = (
    ("win_rate", "Win %", 1),
    ("kd", "K/D", 2),
    ("acs", "ACS", 1),
    ("hs_percent", "Headshot %", 1),
)
# A chart is drawn only with this many periods that have a value, and only if
# they are not all the same: fewer points, or a flat line, carry no trend.
MIN_TREND_POINTS = 3

# How many matches the match list shows, and the choices it offers.
RECENT_CHOICES = ("20", "50", "100", "all")


def stat_row(name, totals):
    """One table row: the counts as stored, and the rates stats.derive works out."""
    return {
        "label": name,
        "wins": totals["wins"],
        "first_bloods": totals["first_bloods"],
        "aces": totals["aces"],
        "flawless": totals["flawless_rounds"],
        **stats.derive(totals),
    }


def overall(conn, selection, params):
    filters = selection.filters
    name = "Combined" if selection.account == COMBINED else selection.account
    rows = []
    if len(selection.chosen) > 1:
        rows = [
            stat_row(
                label(account), db.headline_stats(conn, [account["puuid"]], **filters)
            )
            for account in selection.chosen
        ]
    dates = {key: filters[key] for key in ("season", "start", "end")}
    return {
        "template": "overall",
        "headline": stat_row(
            name, db.headline_stats(conn, selection.puuids, **filters)
        ),
        "accounts": rows,
        "standings": db.standings(
            conn, [account["puuid"] for account in selection.chosen], **dates
        ),
    }


def trend_charts(rows):
    """Return the measures worth charting over these rows, oldest first."""
    charts = []
    for key, title, places in MEASURES:
        values = [row[key] for row in rows]
        known = [value for value in values if value is not None]
        if len(known) >= MIN_TREND_POINTS and max(known) > min(known):
            charts.append(
                {
                    "key": key,
                    "title": title,
                    "element_id": f"chart-{key}",
                    "data": {
                        "title": title,
                        "places": places,
                        "labels": [row["label"] for row in rows],
                        # Shown in the tooltip: a 0% month of one game is
                        # not a 0% month of forty.
                        "matches": [row["matches"] for row in rows],
                        "values": [
                            None if value is None else round(value, places)
                            for value in values
                        ],
                    },
                }
            )
    return charts


def table(conn, selection, split):
    rows = [
        stat_row(row["split_value"], row)
        for row in db.split_stats(conn, split, selection.puuids, **selection.filters)
    ]
    return {
        "template": "split",
        "rows": rows,
        "charts": trend_charts(rows) if split in TRENDS else [],
    }


def agent_maps(conn, selection, params):
    filters = selection.filters
    maps = {}
    for row in db.agent_map_stats(conn, selection.puuids, **filters):
        maps.setdefault(row["agent"], []).append(row)

    agents = []
    for agent in db.split_stats(conn, "agent", selection.puuids, **filters):
        rows = maps.get(agent["split_value"], [])
        best = stats.best_map(rows)
        agents.append(
            {
                **stat_row(agent["split_value"], agent),
                "maps": [
                    {**stat_row(row["map"], row), "best": row["map"] == best}
                    for row in rows
                ],
            }
        )
    return {
        "template": "agent_map",
        "agents": agents,
        "min_matches": stats.BEST_MAP_MIN_MATCHES,
    }


def weapons(conn, selection, params):
    rows = db.weapon_stats(conn, selection.puuids, **selection.filters)
    all_kills = sum(row["kills"] for row in rows)
    return {
        "template": "weapon",
        "rows": [{**row, **stats.derive_weapon(row, all_kills)} for row in rows],
    }


def sides(conn, selection, params):
    rows = db.side_stats(conn, selection.puuids, **selection.filters)
    return {
        "template": "side",
        "rows": [{**row, **stats.derive_side(row)} for row in rows],
    }


def outcome(row):
    """W, L or D for one appearance from db.match_series."""
    if row["wins"]:
        return "W"
    if row["team_rounds_won"] == row["team_rounds_lost"]:
        return "D"
    return "L"


def sparkline(values, width=320, height=48, pad=4):
    """Lay out values, oldest first, as SVG polyline segments.

    Returns the segments (a None value, a match with no shots, breaks the line),
    the newest point, and the lowest and highest values. Scaled from the lowest
    value to the highest; equal values sit on the middle line.
    """
    known = [value for value in values if value is not None]
    if not known:
        return None
    low, high = min(known), max(known)
    step = (width - 2 * pad) / max(len(values) - 1, 1)

    def y(value):
        if high == low:
            return height / 2
        return pad + (high - value) / (high - low) * (height - 2 * pad)

    segments, current = [], []
    points = []
    for position, value in enumerate(values):
        if value is None:
            if current:
                segments.append(current)
            current = []
            continue
        point = (round(pad + position * step, 1), round(y(value), 1))
        current.append(point)
        points.append(point)
    if current:
        segments.append(current)

    return {
        "width": width,
        "height": height,
        "segments": [" ".join(f"{x},{y}" for x, y in segment) for segment in segments],
        "last": points[-1] if values[-1] is not None else None,
        "low": low,
        "high": high,
    }


def matches(conn, selection, params):
    recent = params.get("recent", RECENT_CHOICES[0])
    if recent not in RECENT_CHOICES:
        recent = RECENT_CHOICES[0]
    limit = None if recent == "all" else int(recent)
    rows = db.match_series(conn, selection.puuids, **selection.filters, limit=limit)

    appearances = [
        {
            **row,
            **stats.derive(row),
            "account": f"{row['name']}#{row['tag']}",
            "outcome": outcome(row),
        }
        for row in rows
    ]
    oldest_first = [row["hs_percent"] for row in reversed(appearances)]
    return {
        "template": "matches",
        "rows": appearances,
        "recent": recent,
        "recent_choices": RECENT_CHOICES,
        "sparkline": sparkline(oldest_first),
    }


BUILDERS = {
    "overall": overall,
    "agent-map": agent_maps,
    "weapon": weapons,
    "side": sides,
    "matches": matches,
}


def build(conn, selection, split, params):
    """Return the panel's context for one split: its template name and its figures."""
    if split in TABLE_SPLITS:
        return table(conn, selection, split)
    return BUILDERS[split](conn, selection, params)


def status(conn):
    """Each account's sync point and newest match, and the latest ingest runs."""
    return {
        "accounts": [{**row, "label": label(row)} for row in db.account_status(conn)],
        "runs": db.ingest_runs(conn),
    }
