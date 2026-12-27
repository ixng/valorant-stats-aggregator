"""Tests for the manage.py commands: that each reaches its module, and the checks before it.

The modules' own behaviour is tested in their own files, through main(argv).
These go through call_command, so Django's parsing of the same arguments and
the exit status are covered too.
"""

import pytest
from conftest import ME, add_match
from django.core.management import call_command, get_commands
from django.core.management.base import CommandError

import db
from matches.management.commands import rebuild as rebuild_command
from matches.management.pipeline import PipelineCommand


def test_every_script_has_a_command():
    commands = get_commands()

    for name in ("ingest", "report", "rebuild", "export", "resolve"):
        assert commands.get(name) == "matches", name


def test_report_runs_through_manage_py(conn, capsys):
    add_match(conn, "match-1", [(ME, {"kills": 17})])

    call_command("report", "--account", "me#tag")

    me = next(
        line
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("me#tag")
    )
    assert me.split()[1] == "1"


def test_a_failed_run_exits_non_zero(conn, capsys):
    with pytest.raises(SystemExit) as exit:
        call_command("report", "--start", "soon")

    assert exit.value.code == 1
    assert "not a date or time" in capsys.readouterr().err


def test_commands_refuse_a_database_with_unapplied_migrations(conn):
    """Otherwise ingest would fail on a missing table with a traceback."""
    db.execute(conn, "DELETE FROM django_migrations WHERE app = 'matches'")

    with pytest.raises(CommandError, match="unapplied migrations for matches"):
        PipelineCommand().check_migrations()


def test_a_migrated_database_passes_the_check(conn):
    PipelineCommand().check_migrations()


def test_rebuild_skips_the_check_because_it_migrates_its_own_copy():
    assert rebuild_command.Command.requires_migrations_checks is False
    assert PipelineCommand.requires_migrations_checks is True
