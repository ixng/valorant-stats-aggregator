"""Reading the dashboard's filters from a request.

The URL is /stats/{account}/{split}, the Worker's own scheme, with the filters
in the query string:

    account   repeatable "name#tag", only under /stats/combined: combine just
              these. None given means every stored account, as on the Worker.
    season    an act such as e11a5, or "all" for every act combined. Without it
              the latest act is shown, as on the Worker.
    start     a UTC date or time; only matches from then on.
    end       a UTC date or time; only matches before then.

Everything is checked here against what is stored, so a view never passes an
unchecked value to a query.
"""

from dataclasses import dataclass, field
from urllib.parse import urlencode

from django.http import Http404

import db

COMBINED = "combined"
QUEUE_ID = "competitive"


def label(account):
    """An account's name as the URL and the page show it: name#tag."""
    return f"{account['name']}#{account['tag']}"


@dataclass
class Selection:
    """What one request asked for, checked against what is stored."""

    account: str
    stored: list
    chosen: list
    season: str | None
    seasons: list
    start: str | None = None
    end: str | None = None
    # The values exactly as given, so the form shows what was typed.
    raw: dict = field(default_factory=dict)
    error: str | None = None

    @property
    def puuids(self):
        """None for every stored account, the same meaning the queries give it."""
        if self.account == COMBINED and len(self.chosen) == len(self.stored):
            return None
        return [account["puuid"] for account in self.chosen]

    @property
    def filters(self):
        """The keyword arguments every db query takes."""
        return {
            "queue_id": QUEUE_ID,
            "season": self.season,
            "start": self.start,
            "end": self.end,
        }

    @property
    def query(self):
        """The query string that keeps these filters on a link to another split."""
        pairs = [(key, value) for key, value in self.raw.items() if key != "account"]
        if self.account == COMBINED:
            pairs += [("account", value) for value in self.raw.get("account", [])]
        encoded = urlencode(pairs)
        return f"?{encoded}" if encoded else ""

    @property
    def chosen_labels(self):
        return {label(account) for account in self.chosen}


def read(conn, account, params):
    """Return the Selection for an /stats/{account} path and its query string.

    Raises Http404 for an account in the path that is not stored. A bad
    filter is not an error page: it comes back as Selection.error, with the
    form still showing what was typed, so it can be corrected.
    """
    stored = db.all_accounts(conn)
    seasons = [row["season"] for row in db.seasons(conn, QUEUE_ID)]
    raw = {}

    if account == COMBINED:
        wanted = params.getlist("account")
        chosen = [a for a in stored if label(a) in wanted] if wanted else list(stored)
        unknown = sorted(set(wanted) - {label(a) for a in stored})
        # Every account ticked is the same as none named, and the shorter URL.
        if wanted and set(wanted) != {label(a) for a in stored}:
            raw["account"] = wanted
    else:
        chosen = [a for a in stored if label(a) == account]
        if not chosen:
            raise Http404(f"{account} is not a stored account")
        unknown = []

    selection = Selection(
        account=account, stored=stored, chosen=chosen, season=None, seasons=seasons
    )
    if unknown:
        selection.error = f"{', '.join(unknown)} is not a stored account"

    asked = params.get("season", "").strip()
    if asked:
        raw["season"] = asked
    if asked == "all":
        selection.season = None
    elif not asked:
        selection.season = seasons[0] if seasons else None
    elif asked in seasons:
        selection.season = asked
    else:
        selection.error = f"no {QUEUE_ID} matches are stored for act {asked}"

    for bound in ("start", "end"):
        text = params.get(bound, "").strip()
        if not text:
            continue
        raw[bound] = text
        try:
            setattr(selection, bound, db.time_bound(text))
        except ValueError as error:
            selection.error = str(error)

    if selection.start and selection.end and selection.start >= selection.end:
        selection.error = "the start must be before the end"

    selection.raw = raw
    return selection
