import resolve
from matches.management.pipeline import PipelineCommand


class Command(PipelineCommand):
    help = resolve.DESCRIPTION

    def handle(self, **options):
        # resolve.main exits by itself, with 1 if any account failed.
        resolve.main()
