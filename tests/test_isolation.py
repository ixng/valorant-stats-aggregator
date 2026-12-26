"""Tests that no test can reach the real database.

pytest-django builds the test database only if, at collection, some test asks
for its db fixture. Ask for it in a way it cannot see, and a test file run on
its own gets no test database: Django stays pointed at the configured one,
which holds real data on a development machine.
"""

import os
import subprocess
import sys

import config


def test_a_database_test_run_alone_never_opens_the_configured_database():
    """One conn test, in a fresh pytest, with DATABASE_URL at a missing database.

    Using the test database works, because Django creates it. Opening the
    configured one fails, because it does not exist.
    """
        # The main run's server, with a database name that does not exist on it.
    server = os.environ["DATABASE_URL"].rsplit("/", 1)[0]
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_db.py::test_shared_match_counts_once_for_the_combined_view",
        ],
        cwd=config.ROOT,
        env={**os.environ, "DATABASE_URL": f"{server}/valstats_missing"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
