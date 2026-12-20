from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """The site's user, empty for now.

    A custom model from the first migration, as Django advises: swapping one in
    later means rewriting the auth tables. Phase 3 adds the fields Riot
    Sign-On needs here, and linked Riot accounts point at it.
    """
