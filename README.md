# ai-calculator-back

Django 6.1 backend for the AI Calculator. The frontend is a React 19 app.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)

## Setup

```bash
uv sync                # creates .venv and installs locked dependencies (dev tools included)
cp .env.example .env   # required for local dev: enables DEBUG and the dev settings
uv run python manage.py migrate
uv run python manage.py runserver
```

The API is served at `http://localhost:8000/api/`.

## Configuration (environment variables)

Settings are read from the environment. `config/settings.py` also loads a `.env` file
from the repository root (next to `manage.py`) if one exists. This happens in **every**
environment, production included, and real environment variables always override the
file. On servers, set real environment variables and don't ship a `.env`. `.env` is
git-ignored: never commit it or put real secrets in `.env.example`.

| Variable | Default | Description |
|---|---|---|
| `DJANGO_DEBUG` | `false` | `true`/`false`. `.env.example` sets it to `true` for local dev |
| `DJANGO_SECRET_KEY` | none | With DEBUG off, startup fails if it is missing, a placeholder (`change-me`…), starts with `django-insecure-`, is shorter than 50 characters, or has fewer than 5 unique characters. With DEBUG on and the key empty, an insecure dev key is used |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000` | Comma-separated frontend origins |
| `CSRF_TRUSTED_ORIGINS` | empty | Comma-separated origins (with scheme) allowed to send unsafe requests cross-origin, e.g. the React app |
| `DATABASE_URL` | SQLite at `db.sqlite3` | e.g. `postgres://user:pass@host:5432/db` (via `dj-database-url`) |
| `DATABASE_CONN_MAX_AGE` | `0` | Seconds to keep database connections open |
| `DJANGO_EMAIL_BACKEND` | console if DEBUG, else SMTP | Django email backend path (sets `MAILERS['default']`) |

### HTTPS and security headers

With DEBUG off, these default to the safe value. Each can be overridden.

| Variable | Default (DEBUG off / on) | Description |
|---|---|---|
| `DJANGO_SECURE_SSL_REDIRECT` | `true` / `false` | Redirect HTTP to HTTPS |
| `DJANGO_SESSION_COOKIE_SECURE` | `true` / `false` | Session cookie only over HTTPS |
| `DJANGO_CSRF_COOKIE_SECURE` | `true` / `false` | CSRF cookie only over HTTPS |
| `DJANGO_SECURE_HSTS_SECONDS` | `3600` / `0` | HSTS max-age. Raise it (for example to `31536000`) once HTTPS works: browsers remember it |
| `DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS` | `false` | Opt-in: affects every subdomain |
| `DJANGO_SECURE_HSTS_PRELOAD` | `false` | Opt-in: hard to undo |
| `DJANGO_SECURE_PROXY_SSL_HEADER` | `false` | Trust `X-Forwarded-Proto: https`. Only enable behind a proxy that sets it |

## Project layout

```
config/   Django project (settings, env helpers, root urls, wsgi/asgi)
core/     Core app; API routes mounted under /api/
```

The Django admin is not installed. Add it back (preferably at a non-default path) when it
is needed.

## API

| Method | Path | Description |
|---|---|---|
| GET, HEAD | `/api/health/` | Health check: `{"status": "ok", "service": "ai-calculator-back", "version": "1"}` |

- `version` is the API contract version, not the package version in `pyproject.toml`.
- Other methods get `405` with `Allow: GET, HEAD`.
- A URL without the trailing slash (`/api/health`) is redirected to `/api/health/`: `301`
  for GET and HEAD, and `308` for other methods, which keeps the method and body. The
  behaviour is the same with DEBUG on or off.

## Development

Tests need `.env` (or `DJANGO_DEBUG=true` in the environment).

```bash
uv run python manage.py test
uv run ruff check .          # lint
uv run ruff format .         # format
```

CI (`.github/workflows/ci.yml`) runs lint, format check, tests, a migrations check and
`check --deploy` with production settings.

## Managing dependencies

```bash
uv add <package>       # add a runtime dependency (updates pyproject.toml and uv.lock)
uv add --dev <package> # add a dev-only dependency
uv remove <package>
uv lock --upgrade      # upgrade locked versions
```

## Before deploying

- Set `DJANGO_DEBUG=false`, a strong `DJANGO_SECRET_KEY`, real `DJANGO_ALLOWED_HOSTS`,
  `DATABASE_URL` and `CSRF_TRUSTED_ORIGINS`.
- Configure SMTP or set `DJANGO_EMAIL_BACKEND`.
- Run `uv run python manage.py collectstatic` (output goes to `staticfiles/`).
- Run `uv run python manage.py check --deploy`. The only warnings left are the opt-in HSTS
  subdomain and preload settings.
