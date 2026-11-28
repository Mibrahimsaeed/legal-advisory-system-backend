"""data integrity: cascading deletes, lowercase emails, model/migration drift

Revision ID: b3c4d5e6f7a8
Revises: d5e6f7a8b9c0
Create Date: 2026-11-26

- Everything a user owns is deleted with the user (ON DELETE CASCADE), and a
  chat's messages with the chat. Audit entries survive their admin
  (admin_id SET NULL). Payments have no foreign key on purpose (revenue history).
- Emails are stored lowercased; a CHECK constraint keeps it that way.
- created_at is NOT NULL on the code and audit tables (the models said so).
- Single-column indexes made redundant by the composite (user_id, created_at)
  style indexes from a1b2c3d4e5f6 are dropped.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b3c4d5e6f7a8"
down_revision: Union[str, None] = "d5e6f7a8b9c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table, column, referred table, ON DELETE)
FOREIGN_KEYS = [
    ("conversations", "user_id", "users", "CASCADE"),
    ("messages", "conversation_id", "conversations", "CASCADE"),
    ("documents", "user_id", "users", "CASCADE"),
    ("password_reset_codes", "user_id", "users", "CASCADE"),
    ("email_verification_codes", "user_id", "users", "CASCADE"),
    ("email_change_codes", "user_id", "users", "CASCADE"),
    ("account_deletion_codes", "user_id", "users", "CASCADE"),
    ("generated_documents", "user_id", "users", "CASCADE"),
    ("subscriptions", "user_id", "users", "CASCADE"),
    ("free_usage", "user_id", "users", "CASCADE"),
    ("admin_audit_log", "admin_id", "users", "SET NULL"),
]
CREATED_AT_TABLES = ["password_reset_codes", "email_verification_codes", "email_change_codes", "admin_audit_log"]
REDUNDANT_INDEXES = [
    ("ix_conversations_user_id", "conversations", "user_id"),
    ("ix_messages_conversation_id", "messages", "conversation_id"),
    ("ix_documents_user_id", "documents", "user_id"),
]


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _replace_foreign_keys(on_delete: bool) -> None:
    # SQLite cannot alter foreign keys in place and is not a production
    # database here; its test schema comes straight from the models.
    if not _is_postgres():
        return
    for table, column, referred, action in FOREIGN_KEYS:
        name = f"{table}_{column}_fkey"
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, referred, [column], ["id"], ondelete=action if on_delete else None)


def upgrade() -> None:
    bind = op.get_bind()

    duplicates = bind.execute(
        sa.text("SELECT lower(email) FROM users GROUP BY lower(email) HAVING count(*) > 1")
    ).scalars().all()
    if duplicates:
        raise RuntimeError(
            "These emails exist more than once with different capitalisation; merge or delete the extra "
            f"accounts first: {', '.join(duplicates)}"
        )
    op.execute("UPDATE users SET email = lower(email) WHERE email <> lower(email)")
    with op.batch_alter_table("users") as batch:
        batch.create_check_constraint("email_lowercase", "email = lower(email)")
        batch.alter_column("is_active", existing_type=sa.Boolean(), server_default=sa.true(), existing_nullable=False)

    with op.batch_alter_table("admin_audit_log") as batch:
        batch.alter_column("admin_id", existing_type=sa.String(36), nullable=True)

    for table in CREATED_AT_TABLES:
        op.execute(f"UPDATE {table} SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL")
        with op.batch_alter_table(table) as batch:
            batch.alter_column("created_at", existing_type=sa.DateTime(timezone=True), nullable=False)

    _replace_foreign_keys(on_delete=True)

    for name, table, _column in REDUNDANT_INDEXES:
        op.drop_index(name, table_name=table)


def downgrade() -> None:
    for name, table, column in REDUNDANT_INDEXES:
        op.create_index(name, table, [column], unique=False)

    _replace_foreign_keys(on_delete=False)

    for table in CREATED_AT_TABLES:
        with op.batch_alter_table(table) as batch:
            batch.alter_column("created_at", existing_type=sa.DateTime(timezone=True), nullable=True)

    op.execute("DELETE FROM admin_audit_log WHERE admin_id IS NULL")
    with op.batch_alter_table("admin_audit_log") as batch:
        batch.alter_column("admin_id", existing_type=sa.String(36), nullable=False)

    with op.batch_alter_table("users") as batch:
        batch.alter_column("is_active", existing_type=sa.Boolean(), server_default=None, existing_nullable=False)
        batch.drop_constraint("email_lowercase", type_="check")
