"""Tests for export_d1, which decides what the public API can show."""

import sqlite3

from conftest import MATE, ME, add_match

import config
import export_d1


def by_key(rows, columns):
    """Index rows by their key columns, so a test can name the one it means."""
    keys = 4 if columns is export_d1.TOTALS_COLUMNS else 2
    return {row[:keys]: dict(zip(columns, row, strict=True)) for row in rows}


def two_acts(conn):
    add_match(
        conn,
        "match-then",
        [(ME, {"kills": 10, "tier_id": 16})],
        season="e9a1",
        started_at="2024-08-01",
    )
    add_match(
        conn,
        "match-now",
        [(ME, {"kills": 30, "tier_id": 21}), (MATE, {"kills": 5})],
        started_at="2026-09-01",
    )


def test_every_act_is_published_alongside_each_act(conn):
    two_acts(conn)

    totals = by_key(export_d1.collect_totals(conn), export_d1.TOTALS_COLUMNS)

    assert totals[("me#tag", "e9a1", "overall", "")]["kills"] == 10
    assert totals[("me#tag", "e11a5", "overall", "")]["kills"] == 30
    assert totals[("me#tag", "", "overall", "")]["kills"] == 40
    # Combined in the current act is one match with two appearances.
    combined = totals[("combined", "e11a5", "overall", "")]
    assert combined["kills"] == 35
    assert combined["matches"] == 1


def test_an_act_an_account_did_not_play_has_no_rows(conn):
    """MATE only played e11a5; an e9a1 row of zeros would read as a real result."""
    two_acts(conn)

    totals = by_key(export_d1.collect_totals(conn), export_d1.TOTALS_COLUMNS)
    standings = by_key(export_d1.collect_standings(conn), export_d1.STANDINGS_COLUMNS)

    assert ("mate#tag", "e11a5", "overall", "") in totals
    assert ("mate#tag", "e9a1", "overall", "") not in totals
    assert ("mate#tag", "e11a5") in standings
    assert ("mate#tag", "e9a1") not in standings


def test_standings_are_per_act_and_never_combined(conn):
    two_acts(conn)

    standings = by_key(export_d1.collect_standings(conn), export_d1.STANDINGS_COLUMNS)

    assert standings[("me#tag", "e9a1")]["current_tier"] == "Platinum 2"
    assert standings[("me#tag", "")]["current_tier"] == "Ascendant 1"
    assert standings[("me#tag", "")]["peak_tier_id"] == 21
    assert not any(account == "combined" for account, _ in standings)


def test_seasons_are_listed_newest_first(conn):
    two_acts(conn)

    seasons = export_d1.collect_seasons(conn)

    assert [row[0] for row in seasons] == ["e11a5", "e9a1"]


def test_quote_escapes_text_and_writes_null():
    assert export_d1.quote("it's") == "'it''s'"
    assert export_d1.quote(None) == "NULL"
    assert export_d1.quote(7) == "7"


def test_the_export_loads_into_the_published_schema(conn, tmp_path, monkeypatch):
    """Runs main against a real file and loads its output into worker/schema.sql.

    Catches a column added to the export but not the schema, or the reverse,
    which neither side's own tests would notice.
    """
    two_acts(conn)
    source = tmp_path / "valstats.db"
    conn.backup(sqlite3.connect(source))
    out = tmp_path / "stats.sql"
    monkeypatch.setattr(config, "DB_PATH", source)
    monkeypatch.setattr(config, "OUT_PATH", out)

    assert export_d1.main() == 0

    d1 = sqlite3.connect(":memory:")
    d1.executescript((config.ROOT / "worker" / "schema.sql").read_text())
    # Twice: the second load must replace the first, not add to it or conflict.
    d1.executescript(out.read_text())
    d1.executescript(out.read_text())
    count = d1.execute(
        "SELECT COUNT(*) FROM totals WHERE account = 'combined' AND split_kind = 'overall'"
    ).fetchone()[0]
    assert count == 3
    assert d1.execute("SELECT COUNT(*) FROM standings").fetchone()[0] == 5


def test_only_the_splits_the_worker_serves_are_published(conn):
    """month and act exist in db.SPLITS, but have no route on the Worker yet."""
    two_acts(conn)

    kinds = {row[2] for row in export_d1.collect_totals(conn)}

    assert kinds == {"overall", "agent", "map", "role"}
