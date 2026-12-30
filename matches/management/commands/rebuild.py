import rebuild
from matches.management.pipeline import PipelineCommand


class Command(PipelineCommand):
    help = rebuild.DESCRIPTION
    # rebuild runs any waiting migration itself.
    requires_migrations_checks = False

    def add_arguments(self, parser):
        rebuild.add_arguments(parser)

    def handle(self, **options):
        self.exit_with(rebuild.run(self.arguments(options)))
