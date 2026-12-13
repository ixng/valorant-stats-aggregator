"""Tests for report's formatting, the one place figures are rounded."""

import sqlite3

import pytest
from conftest import MATE, ME, add_match

import config
import db
import report


def test_a_delta_that_rounds_to_nothing_has_no_minus_sign():
    assert report._cell(-0.04, 6, 1) == "   0.0"


def test_a_real_negative_keeps_its_sign():
    assert report._cell(-0.06, 6, 1) == "  -0.1"


def test_an_undefined_value_is_a_dash():
    assert report._cell(None, 5, 2) == "    -"


# ----------------------------------------------------------------------------
# Choosing accounts
# ----------------------------------------------------------------------------

STORED = [
    {"name": "alt", "tag": "tag", "puuid": "puuid-alt"},
    {"name": "mate", "tag": "tag", "puuid": "puuid-mate"},
    {"name": "me", "tag": "tag", "puuid": "puuid-me"},
]


def test_select_accounts_keeps_the_order_given_and_drops_repeats():
    chosen = report.select_accounts(STORED, ["me#tag", "alt#tag", "me#tag"])

    assert [account["name"] for account in chosen] == ["me", "alt"]


@pytest.mark.parametrize(
    "wanted,message",
    [(["me"], "name#tag"), (["me#tag", "nobody#tag"], "nobody#tag is not stored")],
    ids=["malformed", "unknown"],
)
def test_select_accounts_names_the_bad_entry(wanted, message):
    with pytest.raises(ValueError, match=message):
        report.select_accounts(STORED, wanted)


def test_the_combined_row_covers_only_the_accounts_chosen(
    conn, tmp_path, monkeypatch, capsys
):
    """Through main, so the flags, the selection and the query are tested together."""
    db.save_account(conn, "puuid-alt", "alt", "tag")
    add_match(conn, "match-shared", [(ME, {}), (MATE, {})])
    add_match(conn, "match-alt", [("puuid-alt", {"kills": 7})])
    path = tmp_path / "valstats.db"
    conn.backup(sqlite3.connect(path))
    monkeypatch.setattr(config, "DB_PATH", path)

    status = report.main(["--account", "me#tag", "--account", "alt#tag"])

    lines = capsys.readouterr().out.splitlines()
    combined = next(line for line in lines if line.startswith("combined"))
    assert status == 0
    assert "2 of 3 accounts" in lines[0]
    # Two distinct matches: one shared with MATE, who is not chosen, and ALT's.
    assert combined.split()[1] == "2"
    assert not any(line.startswith("mate#tag") for line in lines)


# ----------------------------------------------------------------------------
# Dates, trends and the series
# ----------------------------------------------------------------------------


def run_report(conn, tmp_path, monkeypatch, capsys, argv):
    path = tmp_path / "valstats.db"
    conn.backup(sqlite3.connect(path))
    monkeypatch.setattr(config, "DB_PATH", path)
    status = report.main(argv)
    output = capsys.readouterr()
    return status, output.out.splitlines(), output.err


def test_start_and_end_narrow_the_headline(conn, tmp_path, monkeypatch, capsys):
    add_match(conn, "match-sep", [(ME, {})], started_at="2026-09-15T12:00:00.1Z")
    add_match(conn, "match-oct", [(ME, {})], started_at="2026-10-15T12:00:00.1Z")

    status, lines, _ = run_report(
        conn,
        tmp_path,
        monkeypatch,
        capsys,
        ["--account", "me#tag", "--start", "2026-10-01", "--end", "2026-11-01"],
    )

    me = next(line for line in lines if line.startswith("me#tag"))
    assert status == 0
    assert "from 2026-10-01 to before 2026-11-01 UTC" in lines[0]
    assert me.split()[1] == "1"


@pytest.mark.parametrize(
    "argv,message",
    [
        (["--start", "soon"], "not a date or time"),
        (
            ["--start", "2026-10-01", "--end", "2026-10-01"],
            "--start must be before --end",
        ),
    ],
)
def test_a_bad_range_is_refused(conn, tmp_path, monkeypatch, capsys, argv, message):
    status, _, error = run_report(conn, tmp_path, monkeypatch, capsys, argv)

    assert status == 1
    assert message in error


def test_agent_map_stars_the_best_map(conn, tmp_path, monkeypatch, capsys):
    db.insert_map(conn, {"map_id": "map-bind", "name": "Bind", "is_standard_map": 1})
    for number in range(5):
        add_match(conn, f"match-a{number}", [(ME, {})], won=int(number < 4))
    for number in range(6):
        add_match(conn, f"match-b{number}", [(ME, {})], won=int(number < 3))
    conn.execute(
        "UPDATE matches SET map_id = 'map-bind' WHERE match_id LIKE 'match-b%'"
    )
    conn.commit()

    status, lines, _ = run_report(
        conn, tmp_path, monkeypatch, capsys, ["--split", "agent-map"]
    )

    assert status == 0
    assert lines[2].split()[:2] == ["Jett", "11"]
    # Most played first, so Bind's 3-3 comes before Ascent's starred 4-1.
    assert lines[3].split()[:2] == ["Bind", "6"]
    assert lines[4].split()[:3] == ["*", "Ascent", "5"]


def test_recent_lists_matches_newest_first_with_a_sparkline(
    conn, tmp_path, monkeypatch, capsys
):
    add_match(
        conn, "match-1", [(ME, {"headshots": 10})], started_at="2026-09-01T12:00:00.1Z"
    )
    add_match(
        conn,
        "match-2",
        [(ME, {"headshots": 40})],
        started_at="2026-09-02T12:00:00.1Z",
        won=0,
        rounds_won=11,
        rounds_lost=13,
    )

    status, lines, _ = run_report(
        conn, tmp_path, monkeypatch, capsys, ["--recent", "5"]
    )

    assert status == 0
    assert lines[2].startswith("2026-09-02 12:00")
    assert "L 11-13" in lines[2]
    assert "W 13-7" in lines[3]
    # Oldest first: the low headshot match, then the high one.
    assert "hs% by match, oldest to newest: ▁█" in lines


def test_sparkline_scales_from_lowest_to_highest():
    assert report.sparkline([10, 20, 30]) == "▁▅█"
    assert report.sparkline([5, 5]) == "▅▅"
    assert report.sparkline([None, 1, 2]) == " ▁█"
    assert report.sparkline([]) == ""


def test_recent_and_split_cannot_be_combined():
    with pytest.raises(SystemExit):
        report.parse_args(["--recent", "5", "--split", "map"])
