# 1. Rate limits and sessions live in Postgres, not Redis

Date: 2026-11-26 · Status: accepted

## Context
Logout used an in-memory set of revoked refresh tokens and chat used an
in-memory rate limiter. Both were forgotten on restart and not shared between
uvicorn workers or Render instances, so a "revoked" token kept working on
another worker and every limit was multiplied by the number of processes.
Redis was in the compose files but nothing used it, and running it on Render
is one more paid service.

## Decision
- `refresh_tokens` records every issued refresh token (by jti). Refresh rotates
  it; reusing a rotated token revokes its whole family.
- `users.token_version` is in every token. Bumping it ends every session
  (password change or reset, email change, deactivation, logout-all).
- `rate_limit_counters` holds fixed-window counters, updated with one atomic
  `INSERT ... ON CONFLICT DO UPDATE ... RETURNING` per request.
- Both sit behind small interfaces (`app/auth/sessions.py`,
  `app/common/rate_limiter.py`), so a Redis adapter can replace them later.

## Consequences
- One extra small write per limited request and per refresh. Fine at this
  project's traffic; revisit (Redis adapter) if limits become a hot path.
- Redis was removed from the dependencies and compose files.
