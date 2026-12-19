"""Initial 3-layer PostgreSQL 16 schema with CHECK constraints (T-07.1).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-18 00:00:00+00:00
"""

from __future__ import annotations

from alembic import op

from engine.infrastructure.db.schema_sql import ALL_TABLE_NAMES, DDL_STATEMENTS

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    for stmt in DDL_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for table_name in reversed(ALL_TABLE_NAMES):
        op.execute(f"DROP TABLE IF EXISTS {table_name} CASCADE;")
