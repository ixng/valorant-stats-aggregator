"""The dashboard's pages. Every one requires login, through the middleware.

One page per split, at /stats/{account}/{split} like the Worker. When htmx
asks (a tab, or a changed filter), only the #main block is sent back and
swapped in place; a normal request, or htmx restoring history, gets the whole
page. The same view serves both, so a link works with JavaScript off too.
"""

from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import patch_vary_headers

import db

from . import filters, panels

# (split, tab name), in tab order. Every split the Worker serves, plus the
# match list, which is private.
TABS = (
    ("overall", "Overview"),
    ("agent", "Agents"),
    ("agent-map", "Agent maps"),
    ("role", "Roles"),
    ("map", "Maps"),
    ("weapon", "Weapons"),
    ("side", "Attack / defence"),
    ("month", "Months"),
    ("act", "Acts"),
    ("matches", "Matches"),
)
SPLITS = [split for split, _ in TABS]


def stats_url(account, split):
    if split == "overall":
        return reverse("dashboard:overall", args=[account])
    return reverse("dashboard:stats", args=[account, split])


def respond(request, template, context, canonical=None):
    """Render the whole page, or only #main when htmx is swapping it in place.

    canonical is the shortest URL for what is shown. htmx pushes it into the
    address bar in place of the form's raw query, which lists empty dates and
    every ticked account.
    """
    swapping = request.headers.get("HX-Request") and not request.headers.get(
        "HX-History-Restore-Request"
    )
    response = render(
        request, "dashboard/_main.html" if swapping else template, context
    )
    if swapping and canonical:
        response["HX-Push-Url"] = canonical
    # The same URL returns two bodies, so a cache must keep them apart.
    patch_vary_headers(response, ["HX-Request"])
    return response


def index(request):
    return redirect("dashboard:overall", filters.COMBINED)


def stats(request, account, split="overall"):
    if split not in SPLITS:
        raise Http404(f"no split called {split}")

    conn = db.connect()
    selection = filters.read(conn, account, request.GET)
    query = selection.query
    context = {
        "selection": selection,
        "split": split,
        "tabs": [
            {"split": name, "title": title, "url": stats_url(account, name) + query}
            for name, title in TABS
        ],
        # The form always combines, so ticking accounts works from any page.
        "form_action": stats_url(filters.COMBINED, split),
        "panel": None,
    }
    canonical = stats_url(account, split) + query
    if not selection.error:
        context["panel"] = panel = panels.build(conn, selection, split, request.GET)
        if split == "matches" and panel["recent"] != panels.RECENT_CHOICES[0]:
            canonical += ("&" if query else "?") + f"recent={panel['recent']}"
    return respond(request, "dashboard/stats.html", context, canonical)


def status(request):
    return render(request, "dashboard/status.html", panels.status(db.connect()))
