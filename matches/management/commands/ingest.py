import ingest
from matches.management.pipeline import PipelineCommand


class Command(PipelineCommand):
    help = ingest.DESCRIPTION

    def add_arguments(self, parser):
        ingest.add_arguments(parser)

    def handle(self, **options):
        self.exit_with(ingest.run(self.arguments(options)))
