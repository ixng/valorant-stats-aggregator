import rebuild
from matches.management.pipeline import PipelineCommand


class Command(PipelineCommand):
    help = rebuild.DESCRIPTION
    # rebuild migrates its own copy, so the database it reads may be behind.
    requires_migrations_checks = False

    def add_arguments(self, parser):
        rebuild.add_arguments(parser)

    def handle(self, **options):
        self.exit_with(rebuild.run(self.arguments(options)))
