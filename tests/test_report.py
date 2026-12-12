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
