import export_d1
from matches.management.pipeline import PipelineCommand


class Command(PipelineCommand):
    help = export_d1.DESCRIPTION

    def handle(self, **options):
        self.exit_with(export_d1.main())
