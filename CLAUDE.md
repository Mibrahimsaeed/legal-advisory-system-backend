# CLAUDE.md

## Agent skills

### Issue tracker

Issues live in GitHub Issues for `Mibrahimsaeed/legal-advisory-system-backend`, managed via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root (created lazily). See `docs/agents/domain.md`.

## Working in this repo

- Services raise domain errors from `app/common/exceptions.py` (never `HTTPException`); `app/main.py` maps them to HTTP.
- Owner-scoped rows are fetched with `app/common/ownership.get_owned` (404 for missing or someone else's).
- Outside services sit behind swappable seams: `get_mailer()`, `get_pipeline()`, `get_storage()`, `get_rate_limiter()`, `google.set_verifier()`.
- New models go in `db/models.py`; foreign keys to `users.id` need `ondelete=`. `alembic check` must stay clean.
- Run the tests on Postgres: `TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/legal_chatbot_test pytest -q -p no:logging` (never point it at `legal_chatbot`).
