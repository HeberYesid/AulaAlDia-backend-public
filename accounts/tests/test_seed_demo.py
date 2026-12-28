from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from accounts.management.commands.seed_demo import USERS
from accounts.models import Tenant, User


@pytest.mark.parametrize("environment,debug", [("production", True), ("local", False), ("", True)])
def test_seed_requires_explicit_local_debug(settings, monkeypatch, environment, debug):
    settings.DEBUG = debug
    monkeypatch.setenv("DJANGO_ENV", environment)
    with pytest.raises(CommandError, match="local"):
        call_command("seed_demo")


@pytest.fixture
def local_demo(settings, monkeypatch, db):
    if settings.DATABASES["default"]["ENGINE"] != "django.db.backends.sqlite3":
        pytest.skip("Demo seeding is SQLite-only")
    settings.DEBUG = True
    monkeypatch.setenv("DJANGO_ENV", "local")


def test_demo_disables_passwords_on_each_run(local_demo):
    output = StringIO()
    call_command("seed_demo", stdout=output)
    users = User.objects.filter(tenant__slug="demo")
    assert users.count() == len(USERS)
    assert all(not user.has_usable_password() for user in users)
    user = users.first()
    user.set_password("temporary-test-value")
    user.save()
    call_command("seed_demo", stdout=output)
    user.refresh_from_db()
    assert not user.has_usable_password()
    assert user.email not in output.getvalue()
    assert user.password not in output.getvalue()


def test_conflicting_account_rolls_back_seed(local_demo):
    email = USERS[-1]["email"]
    existing = User.objects.create(username=email, email=email, is_active=False)
    with pytest.raises(CommandError, match="conflicts"):
        call_command("seed_demo", stdout=StringIO())
    existing.refresh_from_db()
    assert existing.tenant_id is None
    assert not existing.is_active
    assert not Tenant.objects.filter(slug="demo").exists()
    assert not User.objects.filter(email=USERS[0]["email"]).exists()
