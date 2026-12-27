"""One row per run of manage.py ingest, for the dashboard's status page.

Written by db.start_ingest_run when a run begins and completed by
db.finish_ingest_run when it ends, so a run that crashed or was stopped is the
row with no finished_at. Not a match table: rebuild leaves it alone, and its
rows survive a rebuild because the rebuild starts from a copy.

started_at is the key: one process ingests at a time, and the time is kept to
the microsecond. A text key rather than an autoincrement id, so the same SQL
runs on PostgreSQL in 2.6. Times are UTC ISO 8601 text, as everywhere else.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("matches", "0001_initial")]

    operations = [
        migrations.RunSQL(
            sql=(
                "CREATE TABLE ingest_runs "
                "(started_at TEXT NOT NULL PRIMARY KEY, "
                "finished_at TEXT, "
                # sweep, full or match: which of ingest's modes ran.
                "mode TEXT NOT NULL, "
                "new_matches INTEGER, "
                "failed_accounts INTEGER)"
            ),
            reverse_sql="DROP TABLE ingest_runs",
        ),
    ]
