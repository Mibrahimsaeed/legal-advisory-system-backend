# 2. Deleting a user is enforced by ON DELETE CASCADE

Date: 2026-11-26 · Status: accepted

## Context
Admin "delete user" listed every table that references a user and deleted
from each by hand. When `email_verification_codes` was added it was missed,
so on Postgres the delete failed with a foreign-key error (SQLite never
enforced the key, so tests passed).

## Decision
Every foreign key to `users.id` is `ON DELETE CASCADE`, and
`messages.conversation_id` cascades from conversations. `admin_audit_log.admin_id`
is `ON DELETE SET NULL` so the audit trail outlives the admin. `payments.user_id`
has no foreign key on purpose: revenue history is kept.
`delete_user` deletes the user row only (plus the files on disk).

## Consequences
New tables that reference a user must declare `ondelete="CASCADE"` (or SET NULL);
`tests/test_hardening.py::test_admin_delete_removes_everything_the_user_owns`
and `alembic check` in CI catch omissions.
