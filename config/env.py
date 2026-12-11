"""Helpers for reading settings from environment variables."""

import os

from django.core.exceptions import ImproperlyConfigured

# Placeholder values that must never be used as a production secret key.
PLACEHOLDER_SECRET_KEYS = frozenset({'change-me', 'changeme', 'secret', 'dev'})
INSECURE_SECRET_KEY_PREFIX = 'django-insecure-'  # noqa: S105 (a prefix to reject, not a key)

# Same thresholds as Django's security.W009 deploy check.
SECRET_KEY_MIN_LENGTH = 50
SECRET_KEY_MIN_UNIQUE_CHARACTERS = 5

# Local development database, used only while DEBUG is on and DATABASE_URL is unset.
# Dev-only credentials: they match the `db` service in docker-compose.yml.
DEV_DATABASE_URL = 'postgres://ai_calculator:ai_calculator@localhost:5432/ai_calculator'


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def env_int(name, default=0):
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ImproperlyConfigured(f'{name} must be an integer, got {value!r}.') from exc


def env_list(name, default=''):
    value = os.environ.get(name, default)
    return [item.strip() for item in value.split(',') if item.strip()]


def database_url(debug):
    """Return DATABASE_URL, falling back to the local PostgreSQL only while DEBUG is on."""
    value = os.environ.get('DATABASE_URL', '').strip()
    if value:
        return value
    if debug:
        return DEV_DATABASE_URL
    raise ImproperlyConfigured(
        'DATABASE_URL must be set when DJANGO_DEBUG is off, e.g. postgres://user:pass@host:5432/db.'
    )


def weak_secret_key_reason(key):
    """Return why ``key`` is unfit for production, or None if it is acceptable."""
    if not key:
        return 'it is empty'
    if key.strip().lower() in PLACEHOLDER_SECRET_KEYS:
        return 'it is a placeholder value'
    if key.startswith(INSECURE_SECRET_KEY_PREFIX):
        return f'it starts with {INSECURE_SECRET_KEY_PREFIX!r}'
    if len(key) < SECRET_KEY_MIN_LENGTH:
        return f'it is shorter than {SECRET_KEY_MIN_LENGTH} characters'
    if len(set(key)) < SECRET_KEY_MIN_UNIQUE_CHARACTERS:
        return f'it has fewer than {SECRET_KEY_MIN_UNIQUE_CHARACTERS} unique characters'
    return None
