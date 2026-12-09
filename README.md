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

Tests and the type check import the Django settings, so they need `.env` (or
`DJANGO_DEBUG=true` in the environment).

```bash
uv run python manage.py test
uv run ruff check .                     # lint
uv run ruff format .                    # format
uv run mypy .                           # type check (mypy + django-stubs)
uv run coverage run manage.py test      # tests with coverage
uv run coverage report                  # coverage summary; fails below 80%
uv run coverage html                    # optional HTML report in htmlcov/
uv run pre-commit run --all-files       # run every pre-commit hook on the whole repo
```

Tool settings (Ruff, mypy, coverage) live in `pyproject.toml`. Editor settings shared with
the frontend live in `.editorconfig`.

CI (`.github/workflows/ci.yml`) runs lint, format check, type check, tests with coverage
(minimum 80%), a migrations check and `check --deploy` with production settings.

### Git hooks

Hooks are managed by [pre-commit](https://pre-commit.com) (`.pre-commit-config.yaml`).
Install them once per clone:

```bash
uv run pre-commit install   # installs the pre-commit, commit-msg and pre-push hooks
```

| Hook | Runs |
|---|---|
| `pre-commit` | Whitespace, end-of-file and line-ending fixes, YAML/TOML checks, merge-conflict markers, large files, private keys, then `ruff check --fix` and `ruff format` on the staged Python files |
| `commit-msg` | Conventional Commits format check (header at most 100 characters) |
| `pre-push` | `mypy .` and the test suite (needs `.env` or `DJANGO_DEBUG=true`) |

Ruff runs through `uv run`, so the hooks use the same Ruff version as `uv.lock` and CI. If a
fixer changes a file, the commit stops: review the change, `git add` it and commit again.

### Commit messages

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/), the
same rules as the frontend:

```
<type>(<optional scope>): <description>

[optional body]
```

Allowed types: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`,
`chore`, `revert`. Add `!` before the colon for a breaking change. Leave a blank line
between the header and the body. Examples:

```
feat(core): add calculation endpoint
fix: return 405 for unsupported methods
docs(readme): document git hooks
ci!: require Python 3.13
```

In an emergency you can skip the hooks with `git commit --no-verify` (or
`git push --no-verify`). CI still runs lint, format, type and test checks, so fix the
problem before merging.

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
