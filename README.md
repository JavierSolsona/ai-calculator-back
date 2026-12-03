# ai-calculator-back

Django 6.1 backend for the AI Calculator. The frontend is a React 19 app.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)

## Setup

```bash
uv sync                # creates .venv and installs locked dependencies
cp .env.example .env   # required for local dev: enables DEBUG and the dev settings
uv run python manage.py migrate
uv run python manage.py runserver
```

The API is served at `http://localhost:8000/api/`.

## Configuration (environment variables)

Settings are read from the environment. `config/settings.py` also loads `backend/.env`
if it exists, and real environment variables override the file. `.env` is git-ignored:
never commit it or put real secrets in `.env.example`.

| Variable | Default | Description |
|---|---|---|
| `DJANGO_DEBUG` | `false` | `true`/`false`. `.env.example` sets it to `true` for local dev |
| `DJANGO_SECRET_KEY` | none | Required when `DJANGO_DEBUG` is off (startup fails without it). With DEBUG on, an insecure dev key is used |
| `DJANGO_EMAIL_BACKEND` | console if DEBUG, else SMTP | Django email backend path |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000` | Comma-separated frontend origins |

## Project layout

```
config/   Django project (settings, root urls, wsgi/asgi)
core/     Core app; API routes mounted under /api/
```

## API

A request without the trailing slash (`/api/health`) gets a `301` to `/api/health/` for
every method, with DEBUG on or off.

| Method | Path | Description |
|---|---|---|
| GET | `/api/health/` | Health check: `{"status": "ok", "service": "ai-calculator-back", "version": "1"}` |

## Tests

Needs `.env` (or `DJANGO_DEBUG=true` / `DJANGO_SECRET_KEY` in the environment).

```bash
uv run python manage.py test
```

## Managing dependencies

```bash
uv add <package>       # add a dependency (updates pyproject.toml and uv.lock)
uv remove <package>
uv lock --upgrade      # upgrade locked versions
```

## Before deploying

- Set `DJANGO_DEBUG=false`, a strong `DJANGO_SECRET_KEY`, and real `DJANGO_ALLOWED_HOSTS`.
- Configure SMTP (`EMAIL_HOST`, etc.) or set `DJANGO_EMAIL_BACKEND`.
- Run `uv run python manage.py check --deploy`. The remaining warnings (HSTS,
  `SECURE_SSL_REDIRECT`, secure session/CSRF cookies) depend on how HTTPS is terminated
  and should be set for the target environment.
