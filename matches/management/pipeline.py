"""What every pipeline command shares.

Each command in commands/ wraps one module at the repository root: it borrows
the module's arguments, runs it, and exits with the status it returns. The
modules keep their logic; the commands only make manage.py the one way in.
"""

import argparse
import sys

from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.migrations.executor import MigrationExecutor


class PipelineCommand(BaseCommand):
    # Django calls check_migrations before handle when this is on.
    requires_migrations_checks = True

    def check_migrations(self):
        """Refuse to run against a database with unapplied migrations.

        Django's own version only warns, and the command would then fail on a
        missing table with a traceback rather than a sentence.
        """
        executor = MigrationExecutor(connections[DEFAULT_DB_ALIAS])
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        if plan:
            apps = sorted({migration.app_label for migration, _ in plan})
            raise CommandError(
                f"the database has unapplied migrations for {', '.join(apps)}; "
                "run python manage.py migrate first (README, The Django site)"
            )

    @staticmethod
    def arguments(options):
        """Django's parsed options, in the form the modules' run functions read."""
        return argparse.Namespace(**options)

    @staticmethod
    def exit_with(status):
        """Exit with a module's status, so a failed run still exits non-zero."""
        if status:
            sys.exit(status)
