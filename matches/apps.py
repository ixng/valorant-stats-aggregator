from django.apps import AppConfig


class MatchesConfig(AppConfig):
    """The match tables: matches, performances, rounds and their lookups.

    Their schema is created by SQL in migrations/0001_initial.py, not from
    models, because four of their foreign keys reference two-column keys,
    which Django models cannot express (roadmap 2.3).
    """

    name = "matches"
