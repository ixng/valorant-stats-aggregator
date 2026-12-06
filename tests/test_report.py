"""Tests for report's formatting, the one place figures are rounded."""

import report


def test_a_delta_that_rounds_to_nothing_has_no_minus_sign():
    assert report._cell(-0.04, 6, 1) == "   0.0"


def test_a_real_negative_keeps_its_sign():
    assert report._cell(-0.06, 6, 1) == "  -0.1"


def test_an_undefined_value_is_a_dash():
    assert report._cell(None, 5, 2) == "    -"
