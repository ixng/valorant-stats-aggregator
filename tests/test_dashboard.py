"""Route tests for the dashboard: the figures on the rendered page, not status codes.

A route returning 200 while showing the wrong numbers passes a status-code
test. These read the number a person would see, out of the HTML, through the
data-row and data-stat attributes every figure carries, and compare it with a
figure worked out by hand from conftest.STATS: per player-match 20 kills, 20
deaths, 4000 score, 2900 enemy damage dealt and 2500 received, 14 KAST rounds,
25 of 100 shots to the head, over 20 rounds.
"""

import html
import re

import pytest
from conftest import MATE, ME, add_match
from test_db import add_rounds, add_weapon_kills

import db

# ----------------------------------------------------------------------------
# Reading the page
# ----------------------------------------------------------------------------


def blocks(page, row):
    """The HTML of each row with this name, from its data-row to where it ends.

    A name can head a row in more than one table, such as an account in the
    stats and in the ranks, so every one is returned.
    """
    found = []
    for match in re.finditer(f'data-row="{re.escape(html.escape(row))}"', page):
        ends = [page.find(tag, match.start()) for tag in ("</tr>", "</dl>")]
        found.append(page[match.start() : min(end for end in ends if end != -1)])
    assert found, f"no row {row}"
    return found


def block(page, row):
    """The HTML of the first row with this name."""
    return blocks(page, row)[0]


def figure(page, row, stat):
    """The text shown for one stat in a row, tags stripped: "50.0%", "1.17", "-"."""
    for html_block in blocks(page, row):
        found = re.search(
            rf'data-stat="{stat}"[^>]*>(.*?)</(?:td|dd)>', html_block, re.DOTALL
        )
        if found:
            return html.unescape(re.sub(r"<[^>]+>|\s+", "", found.group(1)))
    raise AssertionError(f"no {stat} in row {row}")


@pytest.fixture
def signed_in(client, django_user_model):
    user = django_user_model.objects.create_user(username="ian", password="unused")
    client.force_login(user)
    return client


def page(client, url, **headers):
    response = client.get(url, **headers)
    assert response.status_code == 200, response.status_code
    return response.text


# ----------------------------------------------------------------------------
# The overview, and the counting rule
# ----------------------------------------------------------------------------


@pytest.fixture
def two_matches(conn):
    """match-1 shared by ME and MATE and won; match-2 ME alone, 30 kills, lost."""
    add_match(conn, "match-1", [(ME, {}), (MATE, {})])
    add_match(
        conn,
        "match-2",
        [(ME, {"kills": 30})],
        started_at="2026-09-02T12:00:00Z",
        won=0,
        rounds_won=7,
        rounds_lost=13,
    )


def test_the_overview_shows_the_combined_figures(two_matches, signed_in):
    shown = page(signed_in, "/stats/combined")

    # Kills per appearance first: 20 + 20 + 30. A broken join that dropped
    # rows would change this before it changed the match count.
    assert figure(shown, "Combined", "first_bloods") == "6"
    # Two matches, not three appearances: the shared one counts once.
    assert figure(shown, "Combined", "matches") == "2"
    assert figure(shown, "Combined", "win_rate") == "50.0%"
    # 70 kills over 60 deaths.
    assert figure(shown, "Combined", "kd") == "1.17"
    # 12000 score over 60 rounds, counted once per appearance.
    assert figure(shown, "Combined", "acs") == "200.0"
    # (8700 - 7500) enemy damage over 60 rounds, signed.
    assert figure(shown, "Combined", "dd_delta") == "+20.0"
    assert figure(shown, "Combined", "hs_percent") == "25.0%"


def test_the_overview_lists_each_account_chosen(two_matches, signed_in):
    shown = page(signed_in, "/stats/combined")

    assert figure(shown, "me#tag", "matches") == "2"
    assert figure(shown, "mate#tag", "matches") == "1"
    assert figure(shown, "mate#tag", "win_rate") == "100.0"


def test_ticking_one_account_narrows_every_figure(two_matches, signed_in):
    shown = page(signed_in, "/stats/combined?account=mate%23tag")

    assert figure(shown, "Combined", "matches") == "1"
    assert figure(shown, "Combined", "kd") == "1.00"
    assert "By account" not in shown
    assert "1 of 2 accounts" in shown


def test_one_account_has_a_page_of_its_own_like_the_worker(two_matches, signed_in):
    shown = page(signed_in, "/stats/me%23tag")

    assert figure(shown, "me#tag", "matches") == "2"
    # 50 kills over 40 deaths.
    assert figure(shown, "me#tag", "kd") == "1.25"


def test_rank_and_level_are_per_account(two_matches, signed_in):
    shown = page(signed_in, "/stats/combined")

    assert figure(shown, "me#tag", "rank") == "Diamond2"
    assert figure(shown, "me#tag", "level") == "200"


def test_an_empty_selection_says_so(conn, signed_in):
    shown = page(signed_in, "/stats/combined")

    assert "No competitive matches in this selection." in shown


# ----------------------------------------------------------------------------
# Filters
# ----------------------------------------------------------------------------


def test_the_latest_act_is_shown_unless_another_is_asked_for(conn, signed_in):
    """As on the Worker: a figure over every act describes no period of time."""
    add_match(
        conn, "match-old", [(ME, {})], season="e10a1", started_at="2025-01-01T12:00:00Z"
    )
    add_match(conn, "match-new", [(ME, {})], season="e11a5")

    assert figure(page(signed_in, "/stats/combined"), "Combined", "matches") == "1"
    assert "act e11a5" in page(signed_in, "/stats/combined")
    every = page(signed_in, "/stats/combined?season=all")
    assert figure(every, "Combined", "matches") == "2"
    older = page(signed_in, "/stats/combined?season=e10a1")
    assert figure(older, "Combined", "matches") == "1"


def test_a_date_range_includes_its_start_and_excludes_its_end(conn, signed_in):
    add_match(conn, "match-sep", [(ME, {})], started_at="2026-09-30T23:59:59.5Z")
    add_match(conn, "match-oct", [(ME, {})], started_at="2026-10-01T00:00:00.1Z")

    shown = page(signed_in, "/stats/combined?start=2026-10-01&end=2026-11-01")

    assert figure(shown, "Combined", "matches") == "1"
    assert "from 2026-10-01 to before 2026-11-01 UTC" in shown


@pytest.mark.parametrize(
    "query,message",
    [
        ("season=e99", "no competitive matches are stored for act e99"),
        ("start=soon", "is not a date or time"),
        ("start=2026-10-01&end=2026-10-01", "the start must be before the end"),
        ("account=nobody%23tag", "nobody#tag is not a stored account"),
    ],
)
def test_a_bad_filter_is_explained_and_shows_no_figures(
    two_matches, signed_in, query, message
):
    shown = page(signed_in, f"/stats/combined?{query}")

    assert html.unescape(shown).count(message) == 1
    assert 'data-stat="matches"' not in shown


@pytest.mark.parametrize("url", ["/stats/combined/agents", "/stats/nobody%23tag"])
def test_an_unknown_split_or_account_is_not_found(conn, signed_in, url):
    assert signed_in.get(url).status_code == 404


# ----------------------------------------------------------------------------
# The splits
# ----------------------------------------------------------------------------


def test_the_agent_split(two_matches, signed_in):
    shown = page(signed_in, "/stats/combined/agent")

    assert figure(shown, "Jett", "matches") == "2"
    assert figure(shown, "Jett", "kd") == "1.17"


def test_each_agents_best_map_is_marked(conn, signed_in):
    """Ascent 4-1 is best; Bind's 3-3 is played more but wins less."""
    db.insert_map(conn, {"map_id": "map-bind", "name": "Bind", "is_standard_map": 1})
    for number in range(5):
        add_match(conn, f"match-a{number}", [(ME, {})], won=int(number < 4))
    for number in range(6):
        add_match(conn, f"match-b{number}", [(ME, {})], won=int(number < 3))
    db.execute(
        conn, "UPDATE matches SET map_id = 'map-bind' WHERE match_id LIKE 'match-b%'"
    )

    shown = page(signed_in, "/stats/combined/agent-map")

    assert figure(shown, "Jett", "matches") == "11"
    assert "data-best" in block(shown, "Ascent")
    assert "data-best" not in block(shown, "Bind")
    # Most played first under each agent.
    assert shown.index('data-row="Bind"') < shown.index('data-row="Ascent"')


def test_weapons_keep_kills_with_apart_from_rounds_carried(conn, signed_in):
    add_match(conn, "match-1", [(ME, {})])
    add_rounds(
        conn, "match-1", [("Blue", "Blue", 2, "Vandal"), ("Blue", "Red", 0, "Sheriff")]
    )
    add_weapon_kills(
        conn, "match-1", {"Vandal": ("Weapon", 3), "Ultimate": ("Ability", 1)}
    )

    shown = page(signed_in, "/stats/combined/weapon")

    assert figure(shown, "Vandal", "kills") == "3"
    assert figure(shown, "Vandal", "kill_share") == "75.0"
    assert figure(shown, "Vandal", "rounds") == "1"
    assert figure(shown, "Vandal", "round_win_rate") == "100.0"
    # Never carried, so nothing per round to show.
    assert figure(shown, "Ultimate", "rounds") == "0"
    assert figure(shown, "Ultimate", "kpr") == "-"


def test_attack_and_defence_count_rounds(conn, signed_in):
    """ME is on Blue: attacking in round 0 and won, defending in rounds 1 and 2."""
    add_match(conn, "match-1", [(ME, {})])
    add_rounds(
        conn, "match-1", [("Blue", "Blue", 1), ("Red", "Red", 0), ("Red", "Blue", 2)]
    )

    shown = page(signed_in, "/stats/combined/side")

    assert figure(shown, "attack", "rounds") == "1"
    assert figure(shown, "attack", "round_win_rate") == "100.0"
    assert figure(shown, "defence", "rounds") == "2"
    assert figure(shown, "defence", "round_win_rate") == "50.0"


def test_a_trend_with_enough_varying_periods_is_charted(conn, signed_in):
    for month, kills in (("07", 10), ("08", 20), ("09", 30)):
        add_match(
            conn,
            f"match-{month}",
            [(ME, {"kills": kills})],
            started_at=f"2026-{month}-15T12:00:00Z",
        )

    shown = page(signed_in, "/stats/combined/month")

    assert figure(shown, "2026-09", "kd") == "1.50"
    assert 'data-chart="chart-kd"' in shown
    # The chart's values are the table's, rounded the same way.
    data = re.search(r'id="chart-kd" type="application/json">(.*?)</script>', shown)
    assert '"values": [0.5, 1.0, 1.5]' in data.group(1)
    # Every match won, so win rate is flat: no chart for it.
    assert 'data-chart="chart-win_rate"' not in shown


def test_two_periods_are_not_a_trend(conn, signed_in):
    for month in ("08", "09"):
        add_match(
            conn, f"match-{month}", [(ME, {})], started_at=f"2026-{month}-15T12:00:00Z"
        )

    shown = page(signed_in, "/stats/combined/month")

    assert figure(shown, "2026-09", "matches") == "1"
    assert "<canvas" not in shown


def test_matches_are_listed_newest_first(two_matches, signed_in):
    shown = page(signed_in, "/stats/combined/matches")

    assert figure(shown, "match-2 me#tag", "result") == "L7-13"
    assert figure(shown, "match-2 me#tag", "kda") == "30/20/5"
    assert figure(shown, "match-1 mate#tag", "result") == "W13-7"
    assert shown.index('data-row="match-2 me#tag"') < shown.index(
        'data-row="match-1 me#tag"'
    )
    assert "<polyline" in shown


def test_the_match_list_shows_as_many_as_asked(conn, signed_in):
    for number in range(25):
        add_match(
            conn,
            f"match-{number:02d}",
            [(ME, {})],
            started_at=f"2026-09-{number + 1:02d}T12:00:00Z",
        )

    assert page(signed_in, "/stats/combined/matches").count("<tr data-row=") == 20
    assert (
        page(signed_in, "/stats/combined/matches?recent=all").count("<tr data-row=")
        == 25
    )
    # Anything else falls back to the default rather than reaching the query.
    assert (
        page(signed_in, "/stats/combined/matches?recent=3").count("<tr data-row=") == 20
    )


# ----------------------------------------------------------------------------
# htmx
# ----------------------------------------------------------------------------


def test_htmx_gets_only_the_block_it_swaps(two_matches, signed_in):
    response = signed_in.get("/stats/combined/agent", HTTP_HX_REQUEST="true")

    assert response.text.lstrip().startswith('<div id="main"')
    assert "<html" not in response.text
    assert figure(response.text, "Jett", "matches") == "2"
    assert "HX-Request" in response["Vary"]


def test_htmx_is_told_the_shortest_url_to_push(two_matches, signed_in):
    """The form sends every ticked account and empty dates; the address bar should not."""
    response = signed_in.get(
        "/stats/combined/agent?season=e11a5&start=&end=&account=me%23tag&account=mate%23tag",
        HTTP_HX_REQUEST="true",
    )

    assert response["HX-Push-Url"] == "/stats/combined/agent?season=e11a5"


def test_a_normal_request_and_a_history_restore_get_the_whole_page(
    two_matches, signed_in
):
    assert "<html" in page(signed_in, "/stats/combined/agent")
    restored = page(
        signed_in,
        "/stats/combined/agent",
        HTTP_HX_REQUEST="true",
        HTTP_HX_HISTORY_RESTORE_REQUEST="true",
    )
    assert "<html" in restored


def test_tabs_keep_the_filters(two_matches, signed_in):
    shown = page(signed_in, "/stats/combined?season=all&account=me%23tag")

    assert 'href="/stats/combined/agent?season=all&amp;account=me%23tag"' in shown


# ----------------------------------------------------------------------------
# Status
# ----------------------------------------------------------------------------


def test_status_shows_each_accounts_sync_point_and_the_runs(
    two_matches, conn, signed_in
):
    db.set_synced_through(conn, ME, "2026-09-02T12:00:00Z")
    db.start_ingest_run(conn, "2026-12-20T09:00:00.000000Z", "sweep")
    db.finish_ingest_run(
        conn, "2026-12-20T09:00:00.000000Z", "2026-12-20T09:00:05.000000Z", 3, 0
    )
    db.start_ingest_run(conn, "2026-12-20T10:00:00.000000Z", "full")

    shown = page(signed_in, "/status")

    assert figure(shown, "me#tag", "matches") == "2"
    assert figure(shown, "me#tag", "newest_match") == "2026-09-0212:00"
    assert figure(shown, "me#tag", "synced_through") == "2026-09-0212:00"
    assert figure(shown, "2026-12-20T09:00:00.000000Z", "new_matches") == "3"
    assert figure(shown, "2026-12-20T10:00:00.000000Z", "finished_at") == "Didnotfinish"
    # Newest run first.
    assert shown.index("2026-12-20T10:00") < shown.index("2026-12-20T09:00")
