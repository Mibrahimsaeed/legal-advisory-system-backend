# Smart Legal Advisory System: Backend

FastAPI backend for the Smart Legal Advisory System (FYDP). It handles accounts and login, legal
consultations (chat), document uploads, billing and usage limits, the admin area, and legal sources
(RAG). The web app in `legal-advisory-system-webapp` talks to this API.

**Written for:** anyone setting this up for the first time on their own computer.

## Contents

1. [Tech stack](#tech-stack)
2. [Project structure](#project-structure)
3. [Requirements](#requirements)
4. [Quick start](#quick-start)
5. [Environment variables](#environment-variables)
6. [Database and migrations](#database-and-migrations)
7. [Running the API](#running-the-api)
8. [Admin accounts and demo data](#admin-accounts-and-demo-data)
9. [Running the tests](#running-the-tests)
10. [Docker](#docker)
11. [API overview](#api-overview)
12. [Troubleshooting](#troubleshooting)
13. [Security model](#security-model)
14. [Deploying (Render)](#deploying-render)
15. [Current limits](#current-limits)

## Tech stack

| Part | What it does |
|---|---|
| FastAPI | HTTP API and routing |
| SQLAlchemy 2 (async) + Alembic | Database access and schema migrations |
| PostgreSQL 16 | Database (the only one; local, tests, CI and Render all use it) |
| pydantic / pydantic-settings | Request validation and reading `.env` |
| bcrypt + PyJWT | Password hashing and JWT login tokens |
| pypdf, python-docx | Text extraction from uploaded PDF and Word files |
| Tesseract (pytesseract), pypdfium2 | OCR: text from uploaded pictures and scanned PDF pages |
| structlog | Logging |
| pytest + httpx | Automated tests (run on PostgreSQL through the real migrations) |
| Docker Compose | Optional PostgreSQL and API containers |

## Project structure

```
app/                  Feature code, one folder per area
  main.py             App factory: middleware, error handler, routers, /health
  dependencies.py     Shared FastAPI dependencies (current user, admin check)
  auth/               Accounts: service.py (sign up, login, reset), sessions.py (tokens, rotation, logout),
                      codes.py (6-digit codes), google.py (Google sign-in)
  users/              Profile and account settings
  conversations/      Consultation threads and messages
  chat/               Chat turns (service.run_turn) over HTTP and WebSocket; pipeline_client.py is the AI seam
  documents/          Uploads (PDF, DOCX, TXT, PNG/JPEG), text extraction and OCR (ocr.py), listing and deletion
  generated_docs/     Saved answers and generated documents
  caselaw/            Loader for case-law data files in data/case_law/
  rag/                Legal sources uploaded by admins
  billing/            Plans, payments (demo) and usage limits
  admin/              analytics.py (dashboard numbers), users.py (manage people, audit log), health.py (system page)
  common/             Shared: domain errors, ownership check, rate limiter, mailer, file storage, security headers
config/               Settings (.env), constants, logging setup
db/                   Database session, declarative base, models list, Alembic migrations (db/migrations/)
scripts/              run_dev.sh, start.sh (production), make_admin.py, seed_demo_data.py
docs/adr/             Architecture decisions (why things are the way they are)
GLOSSARY.md           Domain terms used in code and docs
tests/                Pytest suite (uses its own temporary database)
docker/               Dockerfile and Docker Compose files (dev and production)
data/case_law/        Put case-law export files here (.json, .jsonl, .csv)
storage/documents/    Uploaded files are saved here (kept out of git)
requirements-lock.txt Exact package versions (with hashes) the project is tested and deployed with
requirements-dev.txt  Test tools
pyproject.toml        Package list and project metadata
alembic.ini           Alembic (migrations) settings
.env.example          Template for your local .env file
```

## Requirements

- **Python 3.11** (3.11 to 3.13 work). Check with `python3 --version`.
- **pip** and **venv** (included with Python).
- **Git**.
- **Docker Desktop**, for the local PostgreSQL database.

## Quick start

Run these commands inside the `legal-advisory-system-backend` folder.

```bash
# 1. Start PostgreSQL (once; it keeps running in the background)
docker run -d --name legal-chatbot-postgres -p 127.0.0.1:5432:5432 \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=legal_chatbot \
  -v legal_chatbot_pgdata:/var/lib/postgresql/data postgres:16-alpine

# 2. Create a virtual environment and activate it
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 3. Install the exact tested packages, plus the test tools
pip install --require-hashes -r requirements-lock.txt
pip install -r requirements-dev.txt

# 4. Create your local settings file (see Environment variables below)
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # paste this as JWT_SECRET_KEY in .env

# 5. Create the database tables
alembic upgrade head

# 6. Start the API
bash scripts/run_dev.sh

# 7. Check it is running (in a second terminal)
curl http://localhost:8000/health
# {"status": "ok"}
```

Interactive API docs are at <http://localhost:8000/docs> while `APP_ENV=development`.

**Important:** `.env` is never stored in git. Every new clone needs its own `.env` and database.
PostgreSQL is the only supported database: the app refuses to start with any other `DATABASE_URL`.

## Environment variables

Settings are read from `.env` in the backend folder. `.env.example` lists every option with comments.

| Variable | Required | Purpose |
|---|---|---|
| `JWT_SECRET_KEY` | **Yes** | Secret used to sign login tokens: a random value of 32+ characters. Outside development the app refuses to start with a short or example value. |
| `DATABASE_URL` | **Yes** | Database address, e.g. `postgresql+asyncpg://postgres:postgres@localhost:5432/legal_chatbot`. A Render-style `postgres://...` URL is converted automatically. |
| `APP_ENV` | No | Defaults to `production` (safe: no `/docs`, no stack traces). Set `development` locally. |
| `DEBUG` | No | `true` logs SQL statements, and only in development. Default `false`. |
| `CORS_ORIGINS` | **Yes in production** | Comma-separated web app addresses allowed to call the API, e.g. `http://localhost:3000`. `*` is refused outside development. |
| `BILLING_DEMO_MODE` | No | `true` lets `POST /billing/checkout` activate a plan **without payment** (demo only). Default `false`: checkout answers 403. |
| `CODE_HMAC_KEY` | No | Key for hashing the emailed codes. Defaults to one derived from `JWT_SECRET_KEY`. |
| `RATE_LIMIT_ENABLED` | No | `true` (default). Request limits on login, sign up, codes, chat and uploads. |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | No | Database connections per worker (default 5 + 5). Keep workers × total under your database's limit. |
| `STORAGE_DIR` | No | Where uploaded and generated files are saved (default `storage/documents`) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | Login token lifetime (default 30) |
| `REFRESH_TOKEN_EXPIRE_DAYS` | No | Refresh token lifetime (default 7) |
| `MAX_UPLOAD_SIZE_MB` | No | Largest allowed upload (default 20) |
| `OCR_LANGUAGES` | No | Tesseract languages for pictures and scanned pages: `eng` (default) or `eng+urd` (the Docker image has both) |
| `OCR_MAX_PAGES` | No | Scanned PDF pages read with OCR per file (default 10; OCR is slow on small servers) |
| `TESSERACT_CMD` | No | Path to the `tesseract` program if it is not on `PATH`. Without Tesseract, picture uploads are refused with a clear message |
| `CASE_LAW_DATA_DIR` | No | Folder for case-law files (default `data/case_law`) |
| `GOOGLE_CLIENT_IDS` | No | Google sign-in client IDs. Leave empty to turn Google sign-in off. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM` | No | Real email through SMTP. **Use this on your computer**, e.g. Gmail (`smtp.gmail.com`, port 587, a Gmail App Password without spaces). Only used when `BREVO_API_KEY` is empty. |
| `BREVO_API_KEY`, `EMAIL_FROM` | No | Real email through [Brevo](https://www.brevo.com) over HTTPS. **Use this on Render**, whose free plan blocks SMTP. If set, it wins over SMTP. `EMAIL_FROM` must be a sender verified in Brevo, e.g. `Smart Legal Advisory <you@gmail.com>`. |
| *(no email settings)* | | Codes are printed in the backend terminal (development only). |
| `EMAIL_VERIFICATION_REQUIRED` | No | `true` (default): new accounts must enter the 6-digit code emailed at sign up before they can log in. `false` skips this. |
| `PASSWORD_RESET_CODE_MINUTES` | No | Lifetime of sign-up, password reset and email-change codes (default 15) |


## Database and migrations

Migrations live in `db/migrations/versions/`. They must be run in order, and Alembic does this for you.

| Command | What it does |
|---|---|
| `alembic upgrade head` | Brings the database up to the latest version. **Run this after every `git pull` that adds migration files.** |
| `alembic current` | Shows which version your database is on |
| `alembic history` | Lists all migrations |
| `alembic downgrade -1` | Undoes the last migration (development only) |

Do **not** use `alembic revision --autogenerate` for the existing tables. They are already written as
migrations. Only use it when you add a new model, and review the file before running it.

The current latest migration is `c4d5e6f7a8b9` (sessions and rate limits). Before it,
`b3c4d5e6f7a8` added cascading deletes and lowercased every stored email; it stops with a clear message
if two accounts differ only by capitalisation, so merge those first.

`alembic check` must print "No new upgrade operations detected": CI fails if the models and the
migrations disagree. Every model is imported in `db/models.py`; add new ones there.

**Starting fresh locally** (removes all local accounts and data; never on a shared database):

```bash
docker exec legal-chatbot-postgres dropdb -U postgres legal_chatbot
docker exec legal-chatbot-postgres createdb -U postgres legal_chatbot
alembic upgrade head
```

## Running the API

| Command | When to use |
|---|---|
| `bash scripts/run_dev.sh` | Development. Reloads automatically when code changes. Port 8000. |
| `uvicorn app.main:app --port 8000` | Same as above, without the helper script |
| `docker compose -f docker/docker-compose.yml up --build` | Full Docker setup (PostgreSQL and API) |
| `sh scripts/start.sh` | Production: runs migrations, then uvicorn with several workers behind a proxy |

The web app expects the API at `http://localhost:8000`. Set `NEXT_PUBLIC_API_URL` in the web app
(see its README).

## Admin accounts and demo data

Run these from the backend folder, with the virtual environment active.

| Command | What it does |
|---|---|
| `python3 scripts/make_admin.py you@example.com` | Gives admin access to an existing account. Sign up in the app first. |
| `python3 scripts/make_admin.py you@example.com --remove` | Removes admin access |
| `python3 scripts/seed_demo_data.py` | Adds demo users, questions and documents for the admin dashboard. Demo emails end in `@demo.example.com`. Password: `DemoPass123` |
| `python3 scripts/seed_demo_data.py --remove` | Deletes all demo data again |

## Running the tests

The real check runs on PostgreSQL, through the migrations. Create a **throwaway** test database once
(its name must contain `test`: the tests wipe it), then run:

```bash
docker exec legal-chatbot-postgres createdb -U postgres legal_chatbot_test    # once
pytest -q -p no:logging
```

To use another database, set `TEST_DATABASE_URL` (its name must contain `test`). Add `--cov`
for a coverage report. Email goes to an in-memory outbox and uploads to a temporary folder, so tests never
send mail or touch your files.

GitHub Actions (`.github/workflows/ci.yml`) runs, on every pull request: migrations up, `alembic check`,
migrations down and up again, then the tests on PostgreSQL with coverage.
If one fails, copy the test name and the error text when you ask for help.

## Docker

Docker runs PostgreSQL (and optionally the API) for you. Install Docker Desktop first.
Ports are published on `127.0.0.1` only, so the database is not reachable from your network.

**Development (code is mounted, so changes reload):**

```bash
docker compose -f docker/docker-compose.yml up --build
```

The dev file sets `DATABASE_URL` to PostgreSQL itself. Migrations still need to run once:

```bash
docker compose -f docker/docker-compose.yml exec api alembic upgrade head
```

**Production (no code mount, 4 workers, PostgreSQL port not exposed):**

```bash
docker compose -f docker/docker-compose.prod.yml up --build -d
```

Production needs `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` in `.env`. Do not use the
development passwords in production. The image runs as a non-root user, installs the hash-checked
lock file, runs `alembic upgrade head` on start, and contains no `.env`, database or uploads
(see `.dockerignore`). Put a TLS proxy (Caddy, nginx) in front of port 8000.

## API overview

All routes below are on the same server, for example `http://localhost:8000/auth/login`.

| Prefix | Area | Routes |
|---|---|---|
| `/health` | Health check | `GET /health` |
| `/auth` | Sign up, email verification, login, tokens, password reset, Google sign-in | `POST /auth/register`, `POST /auth/verify-email`, `POST /auth/resend-verification`, `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `POST /auth/logout-all`, `POST /auth/forgot-password`, `POST /auth/reset-password`, `POST /auth/google` |
| `/users` | Your profile and account settings | `GET /users/me`, `PATCH /users/me`, `POST /users/me/delete`, `DELETE /users/me`, `POST /users/me/change-password`, `POST /users/me/change-email`, `POST /users/me/change-email/confirm` |
| `/conversations` | Consultation threads | `POST /conversations`, `GET /conversations`, `GET /conversations/with-messages`, `GET /conversations/{id}`, `GET /conversations/{id}/messages`, `DELETE /conversations/{id}` |
| `/chat` | Send a question and get an answer | `POST /chat/{conversation_id}/message`, WebSocket `/chat/{conversation_id}/stream` |
| `/documents` | Upload, list and delete your documents | `POST /documents/upload`, `GET /documents`, `DELETE /documents/{document_id}` |
| `/documents/generated` | Saved answers, generated documents, case-law status | `GET /documents/generated`, `POST /documents/generated`, `GET /documents/generated/{doc_id}/download`, `DELETE /documents/generated/{doc_id}`, `GET /documents/generated/case-law/status`, `POST /documents/generated/case-law` |
| `/billing` | Plans and checkout (demo) | `GET /billing/plans`, `GET /billing/subscription`, `POST /billing/checkout` |
| `/usage` | Your free-plan usage | `GET /usage/me` |
| `/admin` | Admin only: overview, users, questions, documents, system, audit log | `GET /admin/me`, `GET /admin/stats`, `GET /admin/overview`, `GET /admin/users`, `PATCH /admin/users/{user_id}`, `DELETE /admin/users/{user_id}`, `GET /admin/questions`, `GET /admin/documents`, `GET /admin/system`, `GET /admin/audit` |
| `/admin/rag` | Admin only: upload legal sources | `POST /admin/rag/documents`, `GET /admin/rag/jobs/{job_id}` |

Most routes need a login token: send `Authorization: Bearer <access_token>`.

### Sign up with email verification

1. `POST /auth/register` with `{"email", "password", "full_name"}` returns `201` and the profile
   (`"is_email_verified": false`). A 6-digit code is emailed.
2. `POST /auth/verify-email` with `{"email", "code"}` returns login tokens, like `/auth/login`.
3. `POST /auth/resend-verification` with `{"email"}` sends a new code (at most one a minute). Only the
   newest code works.

Rules: codes expire after 15 minutes, 5 wrong tries cancel a code, and at most 10 codes of a kind are
sent per account per day. Until the email is verified, `POST /auth/login` with the right password returns
**`403`** (a wrong password is still `401`). Registering an email that already has an account returns
`409`. Resetting the password with an emailed code, or signing in with Google, also counts as verifying.
Signing in with Google to an account that was never verified removes the password set on it (someone
may have registered the address before its owner) and ends its sessions; the owner is emailed.

### Deleting an account (two steps)

1. `POST /users/me/delete` with `{"email", "password"}` (logged in). A wrong email or password returns
   `403` and sends nothing; otherwise a 6-digit code is emailed to the account's address.
2. `DELETE /users/me` with `{"code"}` closes the account (`204`) and ends every session. Same code rules
   as sign up: 15 minutes, 5 tries, one new code a minute.

### Tokens and sessions

- Access tokens last 30 minutes; refresh tokens 7 days.
- **Refresh tokens are single use.** `POST /auth/refresh` returns a new pair; store the new refresh token.
  Using an old one again is treated as theft and ends that session (both tokens stop working).
- `POST /auth/logout` ends one session; `POST /auth/logout-all` (logged in) ends every session.
- Changing or resetting the password, changing the email, deleting the account, or being deactivated by
  an admin ends every session at once.

### Chat over WebSocket

Connect to `/chat/{conversation_id}/stream`, then send `{"type": "auth", "token": "<access token>"}` as the
first message (within 10 seconds). The server answers `{"type": "ready"}`. Then send
`{"question": "..."}`; the answer arrives as `{"delta": "...", "done": false}` chunks, the last with
`"done": true`. Errors arrive as `{"error": "...", "status": 402}`. `?token=` in the URL still works for
older clients but puts the token in server logs, so avoid it. Browsers must connect from an origin in
`CORS_ORIGINS`.

### Errors and limits

- Someone else's conversation, document or generated file answers **404** (as if it did not exist).
- Too many requests answers **429** with a `Retry-After` header. Limits (per window): login 10 per email
  / 15 min and 30 per IP / 5 min; sign up 20 per IP / hour; code emails 5 per email / hour; code checks
  10 per email / 15 min; chat 20 per user / minute; uploads and generated documents 30 per user / 10 min.
  They are in `app/common/rate_limiter.py`.
- Free plan: 6 questions, then a 6 hour wait. **402** when the limit is reached; a failed answer does
  not use up a question.
- Checkout answers **403** unless `BILLING_DEMO_MODE=true`.

## Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| `jwt_secret_key: Field required` or `database_url: Field required` | No `.env` file, or it is missing a value | `cp .env.example .env`, then set `JWT_SECRET_KEY` |
| `no such table: users` (or any "no such table") | Migrations were not run on this database | `alembic upgrade head` |
| `TypeError: unsupported operand type(s) for |` | Python is older than 3.10 | Install Python 3.11 and create the virtual environment again |
| `ModuleNotFoundError: No module named 'app'` or `'config'` | Command run from the wrong folder | `cd legal-advisory-system-backend` first |
| `ModuleNotFoundError` for another package | Packages not installed, or installed outside the virtual environment | Activate `.venv`, then `pip install --require-hashes -r requirements-lock.txt` |
| `Address already in use` on port 8000 | Another API is still running | Stop it, or use another port: `uvicorn app.main:app --port 8001` |
| Browser says CORS error | Web app address missing from `CORS_ORIGINS` | Add it in `.env`, then restart the API |
| `alembic upgrade head` fails on a Postgres URL | Postgres is not running | `docker compose -f docker/docker-compose.yml up postgres -d` |
| `Unsafe configuration for APP_ENV=production` on start | Weak `JWT_SECRET_KEY` or `CORS_ORIGINS=*` outside development | Set a random 32+ character secret and the real web app address (or `APP_ENV=development` locally) |
| Sign-up or reset code never arrives in development | No email service set (normal) | Look in the API terminal for the printed code |
| Code never arrives on Render, logs show `email_failed` or `email_not_sent_no_mailer` | No mail service, or the Brevo key/sender is wrong (SMTP is blocked on the free plan) | Set `BREVO_API_KEY`, and set `EMAIL_FROM` to a sender verified in Brevo. Codes are never printed outside development. |
| `401 Unauthorized` after a while | Access token expired, or the session was ended | The web app refreshes it automatically. Otherwise log in again. |
| `429 Too Many Requests` | A rate limit was reached | Wait for the number of seconds in `Retry-After` |
| `/docs` gives 404 | `APP_ENV` is not `development` | Set `APP_ENV=development` in your local `.env` |

## Security model

- **Passwords:** bcrypt (cost 12), 8 to 72 bytes. Unknown emails take as long to reject as wrong passwords.
- **Tokens:** HS256 only, with issuer, audience, id and the user's token version checked on every request.
- **Codes:** 6 digits, stored as a keyed hash, 5 attempts counted atomically (parallel guesses can't
  get more), 15 minutes, newest only, daily cap. Responses never reveal whether an email is registered
  (except sign up, which must say the email is taken).
- **Access:** every owned row is fetched by id *and* owner (`app/common/ownership.py`); admin routes
  need an admin account; admins can't change themselves or other admins.
- **Uploads:** PDF, DOCX, TXT or PNG/JPEG pictures, checked by content, read in chunks up to the size limit,
  parsed one at a time in a worker thread with zip-bomb and 40-megapixel picture limits; pictures and scanned
  PDF pages are read with Tesseract OCR inside the server (documents never leave it); stored under random
  names; never served back.
- **Data:** emails are stored lowercased (unique), deleting a user cascades in the database
  (docs/adr/0002), SQL parameters are never logged outside development.
- **HTTP:** strict security headers (CSP, HSTS, no-store on account routes), CORS limited to listed
  origins without credentials, generic 500 errors, no docs or stack traces outside development.

Design decisions are recorded in `docs/adr/`.

## Deploying (Render)

The backend runs on a free Render Web Service. Render's free PostgreSQL expires after about 30 days,
so for a long-lived free setup put the database on **Neon** (or Supabase) and point `DATABASE_URL` at it.
No code change is needed: any PostgreSQL works.

1. **Database.** Neon: create a project (region close to Render, e.g. Singapore), open **Connect**,
   switch **Connection pooling off** and copy the connection string. Neon's `?sslmode=require&channel_binding=require`
   is fine as is: the app converts it for asyncpg. (Render PostgreSQL: use its Internal Database URL.)
2. **Web Service** for this repo, **Docker** runtime (picture uploads need Tesseract, which only the Docker
   image installs):
   - Dockerfile path: `docker/Dockerfile`, Docker build context: `.` (root directory empty)
   - The image runs `sh scripts/start.sh`: the migrations, then the server with `--proxy-headers` so rate
     limits see real client addresses.
   - Health check path: `/health`
   - (The plain Python runtime, build `pip install --require-hashes -r requirements-lock.txt` and start
     `sh scripts/start.sh`, also works, but then picture uploads are refused: no OCR.)
3. **Environment:** `APP_ENV=production`, `DATABASE_URL`, `JWT_SECRET_KEY` (random),
   `CORS_ORIGINS=https://<your web app>`, `BREVO_API_KEY` and `EMAIL_FROM` (Render's free plan blocks SMTP),
   `WEB_CONCURRENCY=1` on the free plan; optionally `GOOGLE_CLIENT_IDS`, `BILLING_DEMO_MODE=true` for a demo.
   The server refuses to start in production without a strong `JWT_SECRET_KEY` and real `CORS_ORIGINS`.
4. **Free plan limits:** the service sleeps after 15 minutes idle (first request then takes about a minute),
   and its disk is temporary, so uploaded and generated files are lost on restart or redeploy
   (database data is safe).
5. After the first deploy with this version, everyone has to log in again once (tokens now carry more
   checks).

## Current limits

- **Chat answers are placeholders** until the AI/GraphRAG pipeline is connected. The hook is in
  `app/chat/pipeline_client.py`.
- **`data/case_law/` is empty.** Add your export files there to use the case-law loader.
- **Checkout is a demo** (only with `BILLING_DEMO_MODE=true`). A real gateway must activate plans from a
  signed webhook.
- **Legal sources uploaded by admins are stored and tracked, but not yet indexed** for search.
- **One email sender at a time:** Brevo if `BREVO_API_KEY` is set, else SMTP, else (development only) codes are
  printed to the terminal.
  Outside development nothing is sent without a mail service.
