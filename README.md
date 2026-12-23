# ai-calculator-back

Django 6.1 backend for the AI Calculator, with an HTTP API built on
[Django REST framework](https://www.django-rest-framework.org/) (DRF). The frontend is a
React 19 app:
[`ai-calculator-front`](https://github.com/JavierSolsona/ai-calculator-front).

This project was built by the
[AI Engineering Team](https://github.com/JavierSolsona/ai-engineering-team-calculator),
a set of Claude Code agents that implement features across this repository and the
frontend.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- [Docker](https://docs.docker.com/get-docker/) with Docker Compose, for PostgreSQL (or the
  whole stack, see [Docker](#docker-local-development))

The database is PostgreSQL (driver: `psycopg`).

## Setup

```bash
uv sync                  # creates .venv and installs locked dependencies (dev tools included)
cp .env.example .env     # required for local dev: enables DEBUG and the dev settings
docker compose up -d db  # local PostgreSQL 17 on localhost:5432
uv run python manage.py migrate
uv run python manage.py runserver
```

The API is served at `http://localhost:8000/api/`.

## Docker (local development)

`docker-compose.yml` runs PostgreSQL (`db`) and the Django dev server (`backend`). It is
for local development only: `DJANGO_DEBUG=true`, Django's `runserver`, dev-only database
credentials.

```bash
docker compose up --build   # start db + backend (add -d to run in the background)
docker compose ps           # both services should be "healthy"
docker compose logs -f backend
docker compose down         # stop; the database volume is kept
docker compose down -v      # stop AND delete the database volume (all data is lost)
```

- Health check: `http://localhost:8000/api/health/`.
- The compose project is named `ai-calculator-back` (`name:` in `docker-compose.yml`), so
  the names are the same in any folder: containers `ai-calculator-back-db-1` and
  `ai-calculator-back-backend-1`, volume `ai-calculator-back_postgres_data`.
- Run the tests in the container (no need to open a shell in it; `DJANGO_DEBUG=true` is
  already set by compose):

  ```bash
  docker compose exec backend python manage.py test
  docker compose exec backend sh -c 'coverage run manage.py test && coverage report'
  docker compose run --rm backend python manage.py test   # if the stack is not running
  ```

  The image sets `COVERAGE_FILE=/tmp/.coverage` because the container user cannot write
  to the bind-mounted `/app`.
- Migrations are applied automatically when the `backend` container starts.
- Create new migrations on the host, not in the container (the container user cannot
  write to the bind-mounted `/app`, so `docker compose exec backend python manage.py
  makemigrations` cannot save the files): `uv run python manage.py makemigrations` (with
  `docker compose up -d db` running). The container applies them on its next start.
- The source is bind-mounted into the container, so edits on the host reload `runserver`
  automatically. Rebuild (`docker compose up --build`) only after changing dependencies
  (`pyproject.toml` / `uv.lock`). The container's virtualenv lives in `/opt/venv`, so the
  host's `.venv` is never used inside it.
- Data is stored in the `postgres_data` volume and survives restarts and `down`.
- The bind mount also brings your host `.env` into the container and Django loads it, but
  the variables set in `docker-compose.yml` (`DJANGO_DEBUG`, `DATABASE_URL`,
  `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`) win.
- Database name and credentials default to `ai_calculator`; override them with
  `POSTGRES_DB`, `POSTGRES_USER` and `POSTGRES_PASSWORD` (in the shell or `.env`).
- To develop on the host with `uv run` instead, start only the database:
  `docker compose up -d db`.
- Ports `8000` (backend) and `5432` (database) are published on `127.0.0.1`. Stop a host
  `runserver` or local PostgreSQL first, or the container cannot bind the port.
- `runserver` detects changes by polling files (`StatReloader`), so reloading also works
  on Docker Desktop (macOS/Windows). If it ever misses a change, run
  `docker compose restart backend`.
- The frontend has its own `docker-compose.yml` in the `ai-calculator-front` repository.
  Start this stack first; the frontend calls the API at `http://localhost:8000`.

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
| `CSRF_TRUSTED_ORIGINS` | DEBUG on: same as `CORS_ALLOWED_ORIGINS`' default; DEBUG off: empty | Comma-separated origins (with scheme) allowed to send unsafe requests (POST…) cross-origin, e.g. the React app. Without it, login/register/logout from the frontend get 403 "Origin checking failed", so set it in production |
| `AUTH_LOGIN_THROTTLE_RATE` | `5/min` | Login attempts allowed per client IP (`<n>/<sec\|min\|hour\|day>`, `n` ≥ 1). Blank uses the default; an invalid value stops startup with `ImproperlyConfigured` |
| `AUTH_REGISTER_THROTTLE_RATE` | `20/hour` | Registration attempts allowed per client IP (same format and checks) |
| `OPERATIONS_CREATE_THROTTLE_RATE` | `60/min` | Operations a logged-in user may create (`POST /api/operations/`), counted per user (same format and checks) |
| `DRF_NUM_PROXIES` | `0` | Number of trusted reverse proxies in front of Django (≥ 0; a negative value stops startup). With `0`, the client IP is `REMOTE_ADDR` and `X-Forwarded-For` is ignored (clients can fake it). Set it when deployed behind a proxy, otherwise every user shares the proxy's IP for throttling |
| `DATABASE_URL` | DEBUG on: `postgres://ai_calculator:ai_calculator@localhost:5432/ai_calculator` (the compose `db`). DEBUG off: none, required | PostgreSQL URL, e.g. `postgres://user:pass@host:5432/db` (via `dj-database-url`). With DEBUG off, startup fails if it is unset |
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
config/             Django project (settings, env helpers, root urls, wsgi/asgi)
core/               Core app; API routes mounted under /api/ (health)
accounts/           Register, login, logout, current user and session status; mounted under /api/auth/
operations/         Calculator operations (store, list, soft delete); mounted under /api/operations/
docker/             Container entrypoint (applies migrations, then runs the command)
Dockerfile          Development image (runserver)
docker-compose.yml  Local stack: PostgreSQL + backend
```

Users are Django's built-in `auth.User` (no custom user model):
`username` and `email` both hold the normalized (trimmed, lower-cased) email, and
`first_name` holds the display name. Passwords are stored as salted PBKDF2-SHA256 hashes
(Django's default hasher) and must be at least 16 characters and pass Django's
similarity, common-password and all-numeric validators.

`operations.Operation` is the first project model (migrations in
`operations/migrations/`). Each row stores one calculation of a user: the canonical
`expression` (e.g. `(7 + 5) * 2 - 4 / 2`), the backend-computed `result`, `created_at` and
`deleted_at`. An expression has 2 to 5 numbers, the operators `+ - * /` with the usual
precedence, parentheses, and a unary minus directly before a number; each number allows
15 integer digits and 10 decimal places. `operations/calculator.py` parses it with a
hand-written recursive-descent parser (never `eval`) and computes with `Decimal` (never
`float`); only the final result is rounded half-even to 10 decimal places. The legacy
columns `operand_a`, `operator` and `operand_b` (two-number calculations, before
migration `0002`) are kept but `NULL` on new rows. Deleting from the API is a soft
delete: `deleted_at` is set and the row is hidden from every listing, but stays in the
database.

The Django admin is not installed. Add it back (preferably at a non-default path) when it
is needed.

## API

| Method | Path | Description |
|---|---|---|
| GET, HEAD | `/api/health/` | Health check: `{"status": "ok", "service": "ai-calculator-back", "version": "1"}` |
| GET | `/api/auth/csrf/` | Sets the `csrftoken` cookie and returns `{"csrfToken": "…"}` |
| POST | `/api/auth/register/` | Create an account (`name`, `email`, `password`). Does not log in. Throttled |
| POST | `/api/auth/login/` | Log in with `email` + `password`; starts a session. Throttled |
| POST | `/api/auth/logout/` | End the session (logged in only) |
| GET | `/api/auth/me/` | The logged-in user, or 401 |
| GET | `/api/auth/session/` | Session status, always 200: `{"authenticated": true, "user": {…}}` or `{"authenticated": false, "user": null}`. `Cache-Control: no-store`, not throttled |
| GET | `/api/operations/` | The logged-in user's non-deleted operations, newest first. Query params: `page`, `page_size` (default 10, max 100), `from` (inclusive) and `to` (exclusive), ISO 8601 datetimes with a timezone offset. Returns `{"operations": […], "count", "page", "page_size", "total_pages"}`. `Cache-Control: no-store` |
| POST | `/api/operations/` | Compute and store `{"expression": "(2 + 3) * 4"}`; returns `201 {"operation": {"id", "expression", "result", "created_at"}}`. Invalid input (e.g. division by zero, unbalanced parentheses, more than 5 numbers) is `400` and nothing is stored. Throttled per user (`429`) |
| DELETE | `/api/operations/{id}/` | Soft-delete one of the user's operations: `204`, or `404` if unknown, another user's or already deleted |

The full contracts (bodies, errors, CSRF flow) are in each feature's `api-contract.md`.

- All endpoints are DRF views that accept and return JSON only (other request content
  types get 415). Errors use DRF's shapes: `{"<field>": ["…"]}` for validation (400) and
  `{"detail": "…"}` for everything else.
- Authentication is the Django session cookie. Unauthenticated requests to protected
  endpoints get `401` with `WWW-Authenticate: Session`. CORS allows credentials for the
  origins in `CORS_ALLOWED_ORIGINS` only.
- Every POST and DELETE needs CSRF: the `csrftoken` cookie plus an `X-CSRFToken` header (from
  `GET /api/auth/csrf/`). This also applies to anonymous register and login. Login and
  logout rotate the token.
- Login and register are throttled per client IP, and creating operations per user (see
  the variables above). Over the limit they return `429` with a `Retry-After` header, which CORS exposes to the
  frontend (`Access-Control-Expose-Headers: Retry-After`). Counters live in Django's cache:
  with the default local-memory cache they are per process and reset on restart, so
  configure a shared cache (e.g. Redis) when running several workers.
- `version` is the API contract version, not the package version in `pyproject.toml`.
- Health accepts only GET and HEAD: other methods get `405` with `Allow: GET, HEAD` (and a
  JSON `{"detail": …}` body).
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

The test suite needs PostgreSQL: the `accounts` and `operations` tests (DRF `APITestCase`) create rows in
a test database. Start the database with `docker compose up -d db` before running
`uv run python manage.py test` on the host, or run the tests in the backend container
(`docker compose exec backend python manage.py test`). Without the database, the test run
fails with a connection error. Only the `core` health tests (`SimpleTestCase`) run without it.

CI (`.github/workflows/ci.yml`) runs lint, format check, type check, tests with coverage
(minimum 80%), `migrate` against a PostgreSQL service, a migrations check and
`check --deploy` with production settings. CI does not use Docker images or compose.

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
  `DATABASE_URL` (required with DEBUG off), `CORS_ALLOWED_ORIGINS` and
  `CSRF_TRUSTED_ORIGINS`. The frontend and the API must share a registrable domain, or the
  `SameSite=Lax` session cookie is not sent.
- Behind a reverse proxy, set `DRF_NUM_PROXIES`. With several workers, configure a shared
  cache so login/register throttling counts across processes.
- The Docker setup in this repository is for local development only (`runserver`,
  DEBUG on); it is not a production image.
- Configure SMTP or set `DJANGO_EMAIL_BACKEND`.
- Run `uv run python manage.py collectstatic` (output goes to `staticfiles/`).
- Run `uv run python manage.py check --deploy`. The only warnings left are the opt-in HSTS
  subdomain and preload settings.
