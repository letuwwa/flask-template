# Flask Template

A Flask API starter with PostgreSQL, SQLAlchemy, and Alembic migrations. It
includes user registration, password hashing, JWT sessions, profile updates, CORS,
and rate limiting. Gunicorn serves the API in Docker, and uv manages Python
and project dependencies.

## Run with Docker Compose

With Docker and Compose installed, copy the environment example:

```bash
cp .env.example .env
openssl rand -hex 32
```

Set `POSTGRES_PASSWORD` in `.env` and use the generated value for
`SECRET_KEY`. Leave `JWT_SECRET_KEY` empty to reuse `SECRET_KEY`. Then start
the stack:

```bash
docker compose up --build --wait
curl -i http://127.0.0.1:5000/
```

`GET /` checks the database and returns `200 {"status":"ok"}` when it can
connect or `503 {"status":"unavailable"}` when the query fails.

The backend uses Python 3.14.10, and Compose runs PostgreSQL 18.7. On startup,
the backend waits for PostgreSQL, applies migrations, cleans expired token
revocations, and starts Gunicorn as an unprivileged user. Compose connects the
backend to the `database` service using `POSTGRES_USER` and
`POSTGRES_PASSWORD`. The host-side `DATABASE_URL` in `.env` is for running
Flask outside Compose.

Both ports bind to `127.0.0.1`. The API uses port `5000` and PostgreSQL uses
`POSTGRES_PORT` (default `5432`). Run `docker compose down` to stop the stack.
The `postgres_data` volume preserves the database. Use
`docker compose down --volumes` only to delete that local database.

## Run Flask locally

Install [uv](https://docs.astral.sh/uv/) and prepare `.env` as above. The project
requires Python 3.14 or newer, and `.python-version` selects Python 3.14 for uv.

Set `DATABASE_URL` in `.env` to match your PostgreSQL user, password, port,
and database. The example uses `postgres@localhost:5432/flask_template`.
Percent-encode reserved URL characters in the username or password.

Use an existing PostgreSQL instance with the configured database created, or
start just the Compose database:

```bash
docker compose up -d --wait database
```

Install the locked dependencies, apply migrations, and start the development
server:

```bash
uv sync --locked
uv run --locked flask --app run.py db upgrade
uv run --locked flask --app run.py run
```

The API is available at `http://127.0.0.1:5000`. Set `FLASK_DEBUG=true` in
your shell if you want the development reloader.

After changing a model, generate a migration, review it, and apply it:

```bash
uv run --locked flask --app run.py db migrate -m "describe change"
uv run --locked flask --app run.py db upgrade
```

## Configuration

Environment variables take precedence over `.env`. The table shows defaults
when a variable is unset. The [environment example](.env.example) sets local
values for both launch methods.

| Variable | Behavior |
| --- | --- |
| `DATABASE_URL` | Required in every mode. Compose supplies its internal URL. |
| `SECRET_KEY` | Required outside debug mode. If set and nonempty, it must be at least 32 bytes in every mode. |
| `JWT_SECRET_KEY` | Optional. If set and nonempty, it must be at least 32 bytes. Otherwise JWT signing uses `SECRET_KEY`. |
| `FLASK_DEBUG` | Defaults to `false` in app configuration. Debug mode uses public development signing keys when no keys are set. |
| `CORS_ORIGINS` | A comma-separated list or `*`. The app default is `*`; Compose and the example allow `http://localhost:3000` and `http://127.0.0.1:3000`. |
| `MAX_CONTENT_LENGTH` | Maximum request body size in bytes. Defaults to `1048576` (1 MiB). |
| `RATELIMIT_STORAGE_URI` | Defaults to `memory://`, which tracks limits separately in each process. Use `redis://<host>:6379` to share limits; the Redis client is included. |
| `TRUSTED_PROXY_COUNT` | Number of reverse proxies that append to `X-Forwarded-For`. Defaults to `0`, which ignores the header. Set it to the exact count: too low groups clients under a proxy address, and too high lets clients spoof theirs. |
| `TOKEN_BLOCKLIST_CLEANUP_INTERVAL` | Interval in seconds between cleanup attempts during authenticated traffic in each process. Defaults to `3600`. |
| `DATABASE_WAIT_TIMEOUT` | Container startup retry budget in seconds. Defaults to `60`. A connection attempt can extend past the deadline. |

Body size, cleanup interval, and startup timeout must be positive integers.
The trusted proxy count must be zero or a positive integer.
Before running multiple workers or replicas, configure shared rate-limit
storage and run migrations once as a separate deployment step.

## API

User routes live in the users module; login, refresh, and logout live in auth.
Send JSON to registration, login, profile updates, and account deletion. For token-based requests, send
`Authorization: Bearer <token>`.

| Method and path | Input | Success |
| --- | --- | --- |
| `GET /` | None | `200` if the database is reachable |
| `POST /users` | Registration JSON | `201` with `user` and `tokens` |
| `POST /auth/login` | `password` and an `identifier`, `email`, or `username` | `200` with `user` and `tokens` |
| `POST /auth/refresh` | Refresh token | `200` with a new `access_token` |
| `POST /auth/logout` | Access or refresh token | `200` after revoking the session |
| `GET /users/me` | Access token | `200` with `user` |
| `PATCH /users/me` | Access token and profile JSON | `200` with updated `user` |
| `DELETE /users/me` | Access token and current `password` JSON | `204` with no body |

Register a user:

```bash
curl -sS http://127.0.0.1:5000/users \
  -H 'Content-Type: application/json' \
  -d '{"email":"user@example.com","username":"exampleuser","first_name":"Example","last_name":"User","password":"example-password-123"}'
```

Use the returned `tokens.access_token` to check the account:

```bash
curl -sS http://127.0.0.1:5000/users/me \
  -H 'Authorization: Bearer <access_token>'
```

Update one or more profile fields with an access token:

```bash
curl -sS -X PATCH http://127.0.0.1:5000/users/me \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer <access_token>' \
  -d '{"first_name":"Updated","username":"updateduser"}'
```

Updates accept `email`, `username`, `first_name`, and `last_name`, using the
same validation and normalization as registration. Omitted fields stay unchanged.
Empty or malformed bodies, invalid values, and unsupported fields (including
`id`, `password`, `password_hash`, `role`, and `is_active`) return `400`.
Email or username conflicts return `409`; failed updates leave the profile
unchanged. Updates apply only to the authenticated user and require an active
account. Responses never include password hashes, and auth and user responses
include `Cache-Control: no-store`.

Permanently delete your account:

```bash
curl -i -X DELETE http://127.0.0.1:5000/users/me \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer <access_token>' \
  -d '{"password":"example-password-123"}'
```

Deletion requires an active account, an access token, and the current password.
Missing or malformed passwords return `400`; an incorrect password returns `401`.
Requests are limited to 5 per minute per client address. Success returns `204`
with no response body and permanently removes the user and their stored token
revocations in one transaction. Other accounts are unaffected. All existing
access and refresh tokens for the deleted user are rejected on subsequent
requests. Repeating deletion with an old token returns `401`.
The email and username can be registered again, but the new account receives a
new ID and cannot use the deleted account's tokens.

The old `/auth/register`, `/auth/me`, and `/auth/admin-only` endpoints have
been removed without aliases. Use `POST /users` and `GET /users/me` for
registration and account lookup; the demo admin endpoint has no replacement.

Registration requires all five fields. Email must have an address-like format
and be at most 255 characters. Usernames must be 3–100 characters and use
letters, numbers, underscores, or hyphens. First and last names must each be
1–30 characters after trimming. Passwords must be 12–128 characters.
Email and username are trimmed and lowercased. Text must be valid UTF-8
and cannot contain NUL characters.

New users receive the `regular` role. The base migration creates the tables
without provisioning an admin. Refresh and account endpoints check the user's
current account status.
Registration is limited to 5 requests per hour per client address and
login to 10 requests per minute.

Access tokens last 15 minutes and refresh tokens last 30 days. Refresh issues
an access token without rotating the refresh token. Logout revokes the
session for both token types. For legacy tokens without a session ID, logout
revokes only the supplied token. Revocations are cleaned at container startup
and periodically during authenticated traffic. Session revocations remain
until access tokens issued near refresh expiry can no longer be accepted.
If you shorten token lifetimes, keep the existing cleanup retention long
enough for previously issued tokens to expire. Run cleanup manually with:

```bash
uv run --locked flask --app run.py cleanup-token-blocklist
```

## Tests and maintenance

The suite uses isolated in-memory SQLite by default. Run it with coverage and
check formatting and lint locally:

```bash
uv run --locked pytest --cov --cov-report=term-missing
uv run --locked ruff format --check .
uv run --locked ruff check .
```

To check PostgreSQL-specific behavior and migration round trips, run against
a dedicated disposable PostgreSQL database:

```bash
uv run --locked pytest --cov --cov-report=term-missing \
  --database-url 'postgresql://<user>:<password>@localhost:<port>/<test-db>'
```

**The suite creates and drops tables and downgrades migrations. Use a
disposable database, separate from development and production data.**

The [GitHub Actions workflow](.github/workflows/tests.yml) runs both database
variants on pushes and pull requests, and supports manual runs. Both coverage
runs enforce the 85% minimum configured in [pyproject.toml](pyproject.toml).
Ruff and Docker startup checks are run separately.

To audit the current locked runtime and development dependencies:

```bash
uv export --locked --no-hashes --no-emit-project --format requirements-txt \
  --output-file /tmp/flask-template-audit-requirements.txt
uvx pip-audit -r /tmp/flask-template-audit-requirements.txt --no-deps --disable-pip
```

## Project layout

| Path | Purpose |
| --- | --- |
| [`run.py`](run.py) and [`app/`](app/) | WSGI entry point, app factory, configuration, models, and routes |
| [`app/routers/auth.py`](app/routers/auth.py) | Login, token refresh, and logout |
| [`app/routers/users.py`](app/routers/users.py) | Registration, account lookup, profile updates, and deletion |
| [`migrations/`](migrations/) | Alembic configuration and database revisions |
| [`docker/`](docker/) | Container entry point and database readiness check |
| [`tests/`](tests/) | API, startup, configuration, and migration tests |
| [`Dockerfile`](Dockerfile) and [`docker-compose.yml`](docker-compose.yml) | Application image and local stack |
| [`AUDIT_REPORT.md`](AUDIT_REPORT.md) | Historical code audit and follow-up |
