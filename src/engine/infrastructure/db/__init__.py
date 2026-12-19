"""PostgreSQL / SQLAlchemy 2.x database layer (T-07.1, ADR-002, ADR-004, ADR-005)."""

from engine.infrastructure.db.schema_sql import (
    ALL_TABLE_NAMES,
    DDL_STATEMENTS,
    apply_ddl_to_sqlite,
)
from engine.infrastructure.db.seeder import (
    SeedReport,
    seed_catalog_and_versions_dbapi,
)

__all__ = [
    "ALL_TABLE_NAMES",
    "DDL_STATEMENTS",
    "SeedReport",
    "apply_ddl_to_sqlite",
    "seed_catalog_and_versions_dbapi",
]
