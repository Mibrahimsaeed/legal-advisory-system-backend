"""add account deletion codes

Revision ID: d5e6f7a8b9c0
Revises: a2b3c4d5e6f7
Create Date: 2026-11-28

Deleting an account now needs a 6-digit code emailed to the account's address
(after the email and password are re-entered). Only a hash of the code is stored.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d5e6f7a8b9c0"
down_revision: Union[str, None] = "a2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "account_deletion_codes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_account_deletion_codes_user_id"), "account_deletion_codes", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_account_deletion_codes_user_id"), table_name="account_deletion_codes")
    op.drop_table("account_deletion_codes")
