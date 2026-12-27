import pathlib

from django.core.management.base import CommandError

import config
import db
import rebuild
from matches.management.pipeline import PipelineCommand


class Command(PipelineCommand):
    """Fill an empty PostgreSQL database from a valstats.db file.

    Replays the file's archived API responses, as rebuild does, rather than
    fetching from the API again: it no longer serves the oldest matches. The
    file is opened read-only, and the load is one transaction, so a run that
    fails partway leaves the database empty and can simply be run again.

    Logins and the ingest_runs history are not match data and do not come
    across.
    """

    help = "Load every match from an SQLite valstats.db into an empty PostgreSQL."

    def add_arguments(self, parser):
        parser.add_argument("path", type=pathlib.Path, help="the SQLite file to read")

    def handle(self, **options):
        path = options["path"]
        target = db.connect()
        if target.vendor != "postgresql":
            raise CommandError(
                f"load_sqlite fills a PostgreSQL database, but this one is "
                f"{target.vendor}; set DATABASE_URL first"
            )
        if not path.is_file():
            raise CommandError(f"{path} is not a file")
        stored = db.fetch_value(target, "SELECT COUNT(*) FROM matches")
        if stored:
            raise CommandError(
                f"the database already holds {stored} matches; "
                "load_sqlite only fills an empty one"
            )

        # as_uri escapes characters that mean something in a URI, such as ? or #.
        source_uri = f"{path.resolve().as_uri()}?mode=ro"
        with (
            rebuild.database("sqlite_source", source_uri) as source,
            db.atomic(target),
        ):
            loaded = rebuild.rebuild(
                source,
                target,
                config.load_maps(config.MAP_PATH),
                config.load_agents(config.AGENT_PATH),
            )
        print(f"loaded {loaded} matches from {path.name}")
