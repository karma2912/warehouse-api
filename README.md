# Warehouse API

Django REST Framework backend for the warehouse management take-home: a 5×5 floor
(A1 = transfer point, 24 storage locations), pallet load/unload, a shuttle status
page, an auditor dashboard with 7-day occupancy history, and admin user management.
Access is role-based (admin / auditor / technician) and enforced on the server.

The UI, plus the main project documents, live in the UI repository:
**https://github.com/karma2912/warehouse-ui** —
[README](https://github.com/karma2912/warehouse-ui#readme) (overview, full local run incl.
Playwright, limitations), [DESIGN.md](https://github.com/karma2912/warehouse-ui/blob/main/DESIGN.md),
[AI_USAGE.md](https://github.com/karma2912/warehouse-ui/blob/main/AI_USAGE.md).

| | |
| --- | --- |
| Hosted API | https://warehouse-api-3c6n.onrender.com (`/health/` is public) |
| Hosted UI | https://warehouse-ui-beige.vercel.app (login: `/login`) |
| Demo usernames | `demo_admin`, `demo_auditor`, `demo_technician` (passwords are not in the repository) |

## Supported runtime

- **Python 3.12** (developed and tested on 3.12.10, see `.python-version`).
- Django 5.2 LTS, DRF 3.18. Exact versions are pinned in `requirements.txt`.
- SQLite locally (no install needed); PostgreSQL when hosted.

## Local setup

Use your own throwaway demo passwords (12+ characters, no spaces). The values below are
local placeholders.

macOS / Linux (bash or zsh):

```bash
python3.12 -m venv .venv          # or: python3 -m venv .venv  (must be 3.12)
source .venv/bin/activate
pip install -r requirements.txt

export SQLITE_PATH=./db.sqlite3                      # optional, this is the default
export CORS_ALLOWED_ORIGINS=http://127.0.0.1:5173    # the UI's origin (needed for the browser)
export EVAL_ADMIN_USERNAME=demo_admin            EVAL_ADMIN_PASSWORD=local-admin-pass-1
export EVAL_AUDITOR_USERNAME=demo_auditor        EVAL_AUDITOR_PASSWORD=local-auditor-pass-2
export EVAL_TECHNICIAN_USERNAME=demo_technician  EVAL_TECHNICIAN_PASSWORD=local-tech-pass-3

python manage.py migrate --noinput
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
```

Windows (PowerShell):

```powershell
python -m venv .venv               # python --version must be 3.12
.venv\Scripts\Activate.ps1         # if blocked: Set-ExecutionPolicy -Scope Process Bypass
pip install -r requirements.txt

$env:SQLITE_PATH = ".\db.sqlite3"
$env:CORS_ALLOWED_ORIGINS = "http://127.0.0.1:5173"
$env:EVAL_ADMIN_USERNAME = "demo_admin";           $env:EVAL_ADMIN_PASSWORD = "local-admin-pass-1"
$env:EVAL_AUDITOR_USERNAME = "demo_auditor";       $env:EVAL_AUDITOR_PASSWORD = "local-auditor-pass-2"
$env:EVAL_TECHNICIAN_USERNAME = "demo_technician"; $env:EVAL_TECHNICIAN_PASSWORD = "local-tech-pass-3"

python manage.py migrate --noinput
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
```

Check it is up: open http://127.0.0.1:8000/health/ → `{"status": "ok"}`.

Instead of setting variables you can copy `.env.example` to `.env` (it is git-ignored
and loaded automatically; real environment variables take precedence).

`evaluation.json` tells the evaluator to set `DJANGO_ALLOWED_HOSTS`,
`CORS_ALLOWED_ORIGINS` (`{ui_url}` plus `http://127.0.0.1:{ui_port}` and
`http://localhost:{ui_port}`, so either loopback spelling of the UI works) and
`DEBUG=false`, run `python manage.py seed_demo` after migrations, and use `/health/` as
the readiness check. It contains no secrets.

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `SQLITE_PATH` | `./db.sqlite3` | SQLite file used when `DATABASE_URL` is not set. |
| `DATABASE_URL` | – | Hosted PostgreSQL, e.g. `postgresql://USER:PASSWORD@HOST/DB?sslmode=require`. Takes precedence over `SQLITE_PATH`. |
| `DATABASE_SSL_REQUIRE` | `true` | Require SSL for `DATABASE_URL` (Neon needs it). |
| `SECRET_KEY` | local fallback | **Required when `DATABASE_URL` is set.** Without `DATABASE_URL` an insecure local-only key is used so evaluation needs no secret. |
| `DEBUG` | `false` | Django debug mode. |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated hostnames. On Render, `RENDER_EXTERNAL_HOSTNAME` is added automatically. |
| `CORS_ALLOWED_ORIGINS` | – (none) | Comma-separated UI origins allowed to call the API (e.g. `http://127.0.0.1:5173`). **Without it the browser UI cannot call the API.** |
| `CSRF_TRUSTED_ORIGINS` | – | Optional; the API uses token auth, so CSRF does not normally apply. |
| `TIME_ZONE` | `Asia/Kolkata` | Defines "a day" for the history chart and `days_in_stock`. |
| `EVAL_ADMIN_USERNAME` / `EVAL_ADMIN_PASSWORD` | `demo_admin` / – | Demo admin for `seed_demo`. |
| `EVAL_AUDITOR_USERNAME` / `EVAL_AUDITOR_PASSWORD` | `demo_auditor` / – | Demo auditor. |
| `EVAL_TECHNICIAN_USERNAME` / `EVAL_TECHNICIAN_PASSWORD` | `demo_technician` / – | Demo technician. |

## Authentication

`POST /api/auth/login/` with `{"username", "password"}` returns `{"token", "user"}`.
Send the token on every other request as `Authorization: Token <token>`.

- Every login creates a new token, so one account can be used in several browsers at
  once. Logout ends only the current session.
- Tokens expire after 7 days. Only a SHA-256 hash of each token is stored.
- Deactivating a user or setting a new password ends all of that user's sessions.

## Endpoints

All responses are JSON. Errors look like
`{"detail": "<message>", "code": "<machine_code>", "errors": {"field": ["..."]}}`
(`errors` only for field problems). `401` = not logged in, `403` = role not allowed.

| Method | Path | Roles | Success | Notable errors |
| --- | --- | --- | --- | --- |
| GET | `/health/` | public | 200 | 503 database unavailable |
| POST | `/api/auth/login/` | public | 200 | 400 `invalid_credentials`, 403 `account_disabled` |
| POST | `/api/auth/logout/` | any | 204 | |
| GET | `/api/auth/me/` | any | 200 | |
| GET | `/api/locations/` | any | 200 – 25 cells (row, then column) with `state` and pallet | |
| GET | `/api/pallets/?status=in_stock\|unloaded&search=&limit=` | any | 200 | 400 bad filter |
| GET | `/api/pallets/<id>/` | any | 200 – includes its movements | 404 |
| GET | `/api/movements/?limit=` (default 20, max 100) | any | 200 – newest first | 400 |
| GET | `/api/shuttle/` | any | 200 | |
| POST | `/api/operations/load/` | technician, admin | 201 `{pallet, location}` | 400; 409 `location_occupied`, `transfer_point_not_allowed`, `duplicate_pallet_number`, `duplicate_barcode` |
| POST | `/api/operations/unload/` | technician, admin | 200 `{pallet, location}` | 400; 409 `location_empty`, `transfer_point_not_allowed`, `pallet_mismatch` |
| GET | `/api/dashboard/` | auditor, admin | 200 | |
| GET, POST | `/api/users/` | admin | 200, 201 | 400 |
| PATCH | `/api/users/<id>/` (`role`, `is_active`) | admin | 200 | 409 `cannot_change_own_access`, `last_active_admin` |
| POST | `/api/users/<id>/set-password/` | admin | 204 | 400 (Django password validators) |

Load body: `{"pallet_number", "barcode", "product_name", "quantity", "location"}`.
Quantity must be a JSON integer from 1 to 100000. Pallet numbers starting with
`PLT-DEMO-` are reserved for demo data. Unload body: `{"location"}` plus an optional
`pallet_id`; if the cell now holds a different pallet, nothing is unloaded (409
`pallet_mismatch`).

## Dashboard history: how daily values are defined

For each of the last 7 calendar days (in `TIME_ZONE`, oldest first), a storage
location counts as **occupied** if its pallet was loaded at or before the end of that
day (23:59:59.999999) and not unloaded by then. **Today** uses the current time
instead, so today's value always equals the live occupied count.
**Free = 24 − occupied.** A1 is never counted. Values come from the pallets' real
`loaded_at` / `unloaded_at` timestamps; the sample history is ordinary data created
through the same load/unload code. See `warehouse/services.py → occupancy_history`.

## Demo data: `seed_demo` and `reset_demo`

`python manage.py seed_demo` is safe to run any number of times:

- For each role it reads `EVAL_<ROLE>_USERNAME` (default `demo_<role>`) and
  `EVAL_<ROLE>_PASSWORD`. Missing users are created; existing ones get the role and
  password from the environment and are re-activated. If a password variable is
  missing, that account is skipped with a warning. Passwords are never printed.
- Makes sure the 25 locations and shuttle `SH-01` exist.
- Adds sample loads/unloads for each of the last 7 days that has no demo activity
  yet. They are generated with a fixed random seed (plus the date) and go through the
  normal load/unload rules, ending with about 10–14 occupied locations. Demo pallets
  are numbered `PLT-DEMO-0001`, … with barcodes `DEMO00000001`, ….
- Never deletes anything and never changes real pallets. Cells used by real pallets
  are avoided, so demo and real pallets never overlap in a cell.
- Running it again on a later day tops up only the new days, so the chart stays
  populated on a long-running demo.

`python manage.py reset_demo --yes-really-reset` is **destructive**. It deletes only
the `PLT-DEMO-*` pallets and their movements, then runs `seed_demo`. Users and
real pallets are kept. It refuses to run without the flag, and refuses when
`DATABASE_URL` is set unless `--allow-hosted-database` is also given. It prints which
database it is resetting.

## Tests

```bash
python manage.py test        # with the virtualenv active; no environment variables needed
```

52 tests (auth and sessions, role matrix, load/unload rules and conflicts,
database-constraint race handling, exact 7-day history values, admin safety rules,
seed idempotency and reset). They run on a temporary in-memory SQLite database and do
not touch `SQLITE_PATH`. The browser end-to-end tests (Playwright) live in the UI
repository.

## Local vs hosted

| | Local evaluation | Hosted demo |
| --- | --- | --- |
| Database | SQLite file at `SQLITE_PATH` | Neon PostgreSQL (free tier) via `DATABASE_URL` |
| Concurrency | SQLite takes the write lock at the start of each transaction (`IMMEDIATE`), so concurrent loads queue up | Row locks (`SELECT … FOR UPDATE`); partial unique indexes are the final guard on both |
| Server | `runserver` | gunicorn on Render (free tier) |
| `SECRET_KEY` | local fallback | must be set |
| Availability | always on | Render free services sleep after ~15 min idle: the first request can take ~30–60 s. Neon also suspends idle compute (first query slightly slower). |

## Deployment (Render + Neon)

1. Create a Neon project and copy the connection string (`…?sslmode=require`).
2. Create a Render **Web Service** from this repository (free instance, Python):
   - Build command: `./build.sh` (installs, collects static files, migrates, runs
     `seed_demo`).
   - Start command: `gunicorn config.wsgi --bind 0.0.0.0:$PORT`
   - Health check path: `/health/`
3. Environment variables on Render: `PYTHON_VERSION=3.12.10`, `DATABASE_URL`,
   `SECRET_KEY` (long random string), `CORS_ALLOWED_ORIGINS=<hosted UI origin>`,
   `DJANGO_ALLOWED_HOSTS` (optional; the `.onrender.com` host is added automatically),
   and the six `EVAL_*` variables holding the hosted demo passwords. These are set only
   in the Render dashboard, never in the repository.
4. Each deploy runs `seed_demo` again, which tops up the sample history (use
   "Manual Deploy" to refresh it on a long-running demo).

## Known limitations

- Render free tier: the service sleeps after ~15 min idle; the first request then takes
  roughly 30–60 s. Neon's free compute also suspends when idle.
- No push channel: the UI polls (map every 3 s). No WebSockets/SSE.
- One read-only shuttle (`SH-01`); operations don't change its status or battery.
- No login rate limiting. Tokens are bearer tokens valid for 7 days (revoked on logout,
  access removal and password reset).
- No DELETE for users or pallets by design (history is kept); no pallet move/edit.
- Hosted sample history is topped up only when the service is redeployed (no free cron).
- Concurrency was load-tested by hand on SQLite; on Postgres it relies on row locks and
  the partial unique indexes (covered by unit tests, including a forced race).
- Developed and tested on Windows; the macOS/Linux commands were not executed.

More in the UI repository's [README](https://github.com/karma2912/warehouse-ui#known-limitations)
and [DESIGN.md](https://github.com/karma2912/warehouse-ui/blob/main/DESIGN.md).
