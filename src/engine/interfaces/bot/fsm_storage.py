"""PostgreSQL / SQLite FSM storage for Telegram bot without Redis (T-08.3, ADR-002).

Stores per-(chat_id, user_id) FSM state and JSON data in a lightweight SQL table
`bot_fsm_states`, avoiding Redis in MVP while preserving full restart durability.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

BOT_FSM_DDL = """
CREATE TABLE IF NOT EXISTS bot_fsm_states (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    state TEXT,
    data_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);
"""


class SqlFsmStorage:
    """DB-API 2.0 FSM storage backed by SQLite (tests) or PostgreSQL (prod)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._conn.execute(BOT_FSM_DDL)
        self._conn.commit()

    def get_state(self, chat_id: int, user_id: int) -> str | None:
        row = self._conn.execute(
            "SELECT state FROM bot_fsm_states WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()
        return str(row[0]) if row is not None and row[0] is not None else None

    def set_state(self, chat_id: int, user_id: int, state: str | None) -> None:
        now = datetime.now(tz=UTC).isoformat()
        self._conn.execute(
            """
            INSERT INTO bot_fsm_states (chat_id, user_id, state, data_json, updated_at)
            VALUES (?, ?, ?, '{}', ?)
            ON CONFLICT(chat_id, user_id)
            DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at
            """,
            (chat_id, user_id, state, now),
        )
        self._conn.commit()

    def get_data(self, chat_id: int, user_id: int) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT data_json FROM bot_fsm_states WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()
        if row is None or not row[0]:
            return {}
        return dict(json.loads(str(row[0])))

    def set_data(self, chat_id: int, user_id: int, data: dict[str, Any]) -> None:
        now = datetime.now(tz=UTC).isoformat()
        payload = json.dumps(data, ensure_ascii=False, sort_keys=True)
        self._conn.execute(
            """
            INSERT INTO bot_fsm_states (chat_id, user_id, state, data_json, updated_at)
            VALUES (?, ?, NULL, ?, ?)
            ON CONFLICT(chat_id, user_id)
            DO UPDATE SET data_json = excluded.data_json, updated_at = excluded.updated_at
            """,
            (chat_id, user_id, payload, now),
        )
        self._conn.commit()

    def update_data(self, chat_id: int, user_id: int, **kwargs: Any) -> dict[str, Any]:
        current = self.get_data(chat_id, user_id)
        current.update(kwargs)
        self.set_data(chat_id, user_id, current)
        return current

    def clear(self, chat_id: int, user_id: int) -> None:
        self._conn.execute(
            "DELETE FROM bot_fsm_states WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        self._conn.commit()
