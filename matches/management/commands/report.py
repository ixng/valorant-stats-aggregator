import report
from matches.management.pipeline import PipelineCommand


class Command(PipelineCommand):
    help = report.DESCRIPTION

    def add_arguments(self, parser):
        report.add_arguments(parser)

    def handle(self, **options):
        self.exit_with(report.run(self.arguments(options)))
