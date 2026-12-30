"""Tests for the web layer: settings read from the environment, and login.

The dashboard's figures are tested in PR 2 (roadmap 2.5). Here, only that the
site is private and that it refuses to start insecurely.
"""

import os
import subprocess
import sys
from urllib.parse import quote

import pytest
from django.urls import reverse

import config

# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------


def load_settings(**env):
    """Import the settings in a fresh interpreter with this environment.

    A subprocess because settings run once per process: the test run's own
    copy is already loaded. Variables set here win over .env, as on a server.
    Returns the completed process; its stdout is DEBUG and SECRET_KEY's
    length, or its stderr explains the failure.
    """
    environment = {**os.environ, "DJANGO_SETTINGS_MODULE": "valstats.settings", **env}
    return subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from django.conf import settings; "
                "print(settings.DEBUG, len(settings.SECRET_KEY))"
            ),
        ],
        cwd=config.ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_settings_refuse_to_start_without_a_secret_key_outside_development():
    result = load_settings(DEBUG="false", SECRET_KEY="")

    assert result.returncode != 0
    assert "SECRET_KEY is not set" in result.stderr


def test_settings_fall_back_to_a_development_key_when_debug_is_on():
    result = load_settings(DEBUG="true", SECRET_KEY="")

    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[0] == "True"


def test_settings_read_the_secret_key_from_the_environment():
    result = load_settings(DEBUG="false", SECRET_KEY="x" * 50)

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False", "50"]


@pytest.mark.parametrize("url", ["", "sqlite:///valstats.db"])
def test_settings_refuse_anything_but_postgresql(url):
    """A fallback would let ingest write matches where the site never looks."""
    result = load_settings(DEBUG="true", DATABASE_URL=url)

    assert result.returncode != 0
    assert "DATABASE_URL must name a PostgreSQL database" in result.stderr


@pytest.mark.parametrize("value", ["", "0", "no", "False", "off", "nonsense"])
def test_debug_is_off_for_anything_but_an_explicit_yes(value):
    result = load_settings(DEBUG=value, SECRET_KEY="x" * 50)

    assert result.stdout.split()[0] == "False", result.stderr


# ----------------------------------------------------------------------------
# Login
# ----------------------------------------------------------------------------

# Every page of the site, as (URL name, arguments). A page added to urls.py
# belongs here too, so these tests prove it is private.
PRIVATE_PAGES = [
    ("dashboard:index", []),
    ("dashboard:overall", ["combined"]),
    ("dashboard:overall", ["me#tag"]),
    *[
        ("dashboard:stats", ["combined", split])
        for split in (
            "agent",
            "agent-map",
            "role",
            "map",
            "weapon",
            "side",
            "month",
            "act",
            "matches",
        )
    ],
    ("dashboard:status", []),
]


@pytest.mark.django_db
@pytest.mark.parametrize("name,args", PRIVATE_PAGES)
def test_pages_send_a_signed_out_visitor_to_login(client, name, args):
    url = reverse(name, args=args)

    response = client.get(url)

    assert response.status_code == 302
    assert response.url == f"{reverse('login')}?next={quote(url)}"


@pytest.mark.parametrize("name,args", PRIVATE_PAGES)
def test_pages_open_for_a_signed_in_user(conn, client, django_user_model, name, args):
    user = django_user_model.objects.create_user(username="ian", password="unused")
    client.force_login(user)

    response = client.get(reverse(name, args=args), follow=True)

    assert response.status_code == 200
    assert "Signed in as ian" in response.text


@pytest.mark.django_db
def test_login_page_is_reachable_signed_out(client):
    response = client.get(reverse("login"))

    assert response.status_code == 200
    assert 'name="password"' in response.text


@pytest.mark.django_db
def test_signing_in_lands_on_the_dashboard(client, django_user_model):
    django_user_model.objects.create_user(username="ian", password="correct horse")

    response = client.post(
        reverse("login"), {"username": "ian", "password": "correct horse"}
    )

    assert response.status_code == 302
    assert response.url == reverse("dashboard:index")


@pytest.mark.django_db
def test_a_wrong_password_does_not_sign_in(client, django_user_model):
    django_user_model.objects.create_user(username="ian", password="correct horse")

    response = client.post(reverse("login"), {"username": "ian", "password": "wrong"})

    assert response.status_code == 200
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_signing_out_needs_a_post(client, django_user_model):
    """A GET to logout must not sign anyone out, or any page could do it with an <img>."""
    user = django_user_model.objects.create_user(username="ian", password="unused")
    client.force_login(user)

    assert client.get(reverse("logout")).status_code == 405
    assert client.post(reverse("logout")).status_code == 302
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_admin_turns_away_a_user_who_is_not_staff(client, django_user_model):
    user = django_user_model.objects.create_user(username="friend", password="unused")
    client.force_login(user)

    response = client.get(reverse("admin:index"))

    assert response.status_code == 302
    assert reverse("admin:login") in response.url


def test_the_user_model_is_the_custom_one(django_user_model):
    """Phase 3 builds on users.User; swapping it in later means rewriting auth."""
    assert django_user_model._meta.label == "users.User"
