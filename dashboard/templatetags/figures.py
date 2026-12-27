"""Rounding for display, the one place a figure is rounded.

The same rules as report.py's: None, a rate with nothing to divide by, shows
as a dash, and a value that rounds to zero never shows a minus sign.
"""

from django import template

register = template.Library()

MISSING = "-"


@register.filter
def fixed(value, places=1):
    """The value to a fixed number of places, or a dash for None."""
    if value is None:
        return MISSING
    places = int(places)
    # Adding 0.0 turns -0.0 into 0.0.
    return f"{round(value, places) + 0.0:.{places}f}"


@register.filter
def delta(value, places=1):
    """A signed value: +7.9, -3.8, or 0.0 with no sign."""
    if value is None:
        return MISSING
    shown = fixed(value, places)
    return f"+{shown}" if float(shown) > 0 else shown


@register.filter
def direction(value):
    """up, down or flat, for colouring a delta where up is good."""
    if value is None or abs(value) < 0.05:
        return "flat"
    return "up" if value > 0 else "down"


@register.filter
def count(value):
    """A stored count, or a dash when nothing was summed."""
    return MISSING if value is None else value


@register.filter
def when(value):
    """A stored UTC time, to the minute: 2026-12-09 03:41."""
    if not value:
        return MISSING
    return value[:16].replace("T", " ")
