"""Django settings for valstats.

Everything that differs between a laptop and a server is read from the
environment, through .env as HENRIK_KEY already is, so deploying is a change of
variables and never of code (roadmap 2.0). The variables:

    DEBUG           "true" on a development machine. Off unless set, so a
                    server that forgot it fails closed rather than showing
                    tracebacks to the world.
    SECRET_KEY      Required unless DEBUG is on. Signs sessions and CSRF tokens.
    ALLOWED_HOSTS   Comma-separated host names the site answers to.
    DATABASE_URL    Required, and has to be PostgreSQL: postgres:///valstats is
                    the local server.

Paths come from config.py, as the pipeline's do, so nothing depends on the
directory the code is run from.
"""

import os

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

import config

BASE_DIR = config.ROOT

# Values already in the environment win over .env, so CI and a server's own
# environment are never overridden by a stray file.
load_dotenv(BASE_DIR / ".env")


def env_flag(name, default=False):
    """Read an on/off environment variable. Only true, 1 and yes mean on."""
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("true", "1", "yes")


DEBUG = env_flag("DEBUG")

SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured(
            "SECRET_KEY is not set. Set it in the environment, or set DEBUG=true "
            "in .env on a development machine."
        )
    # Only ever used with DEBUG on. Sessions signed with it are worthless
    # anywhere else, which is the point.
    SECRET_KEY = "django-insecure-development-only"

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("ALLOWED_HOSTS", "").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "users",
    "matches",
    "dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Every page requires a signed-in user unless its view opts out with
    # login_not_required, as the login page itself does. A new page is private
    # by default, so forgetting a decorator cannot publish it.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "valstats.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "valstats.wsgi.application"

# One database, which the pipeline and the site share. No fallback: with one, a
# terminal missing the variable would write matches somewhere nobody reads.
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if not DATABASE_URL.startswith(("postgres://", "postgresql://")):
    raise ImproperlyConfigured(
        "DATABASE_URL must name a PostgreSQL database, such as "
        "postgres:///valstats. Set it in .env."
    )
DATABASES = {"default": dj_database_url.parse(DATABASE_URL)}

AUTH_USER_MODEL = "users.User"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard:index"
LOGOUT_REDIRECT_URL = "login"

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "en-gb"

# Match times are stored as UTC text, and Django keeps its own times in UTC
# too. Conversion to local time happens at display, if at all.
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
# The site's CSS and JavaScript, including the vendored htmx and Chart.js.
STATICFILES_DIRS = [BASE_DIR / "static"]

# Where collectstatic gathers every static file, for Nginx to serve. Django
# serves none itself once DEBUG is off.
STATIC_ROOT = os.environ.get("STATIC_ROOT", BASE_DIR / "staticfiles")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Cookies only over HTTPS once off a development machine. Nginx handles HTTPS, 
# so the flags are set here and the proxy header is trusted.
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
