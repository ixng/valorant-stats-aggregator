"""Tests that no test can reach the real database.

pytest-django builds the in-memory test database only if, at collection,
some test asks for its db fixture. Ask for it in a way it cannot see, and a
test file run on its own gets no test database: Django stays pointed at the
configured file, which is valstats.db on a development machine.
"""

import os
import subprocess
import sys

import config


def test_a_database_test_run_alone_never_opens_the_configured_file(tmp_path):
    """One conn test, in a fresh pytest, with DATABASE_URL at a file that does not exist.

    SQLite creates a file the moment anything connects to it, so the file
    existing afterwards means the test reached it.
    """
    real = tmp_path / "real.db"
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
        env={**os.environ, "DATABASE_URL": f"sqlite:///{real}"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert not real.exists()
