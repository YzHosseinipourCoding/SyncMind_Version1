
import json
import os
import sqlite3
from contextlib import contextmanager
from typing import Dict, Any

DB_NAME = "syncmind.db"
USERS_JSON = os.path.join("data", "users.json")


def _ensure_data_dir() -> None:
    os.makedirs("data", exist_ok=True)


@contextmanager
def get_connection():
    _ensure_data_dir()
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    _ensure_data_dir()
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                password TEXT NOT NULL,
                roles TEXT NOT NULL,
                classes TEXT NOT NULL DEFAULT '[]',
                exams TEXT NOT NULL DEFAULT '[]',
                managed_by TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()
    migrate_users_from_json()


def migrate_users_from_json() -> None:
    """Best-effort migration from legacy data/users.json into SQLite."""
    if not os.path.exists(USERS_JSON):
        return

    try:
        with open(USERS_JSON, "r", encoding="utf-8") as f:
            legacy = json.load(f)
    except Exception:
        return

    if not legacy:
        return

    with get_connection() as conn:
        existing = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if existing > 0:
            return

        for username, data in legacy.items():
            roles = data.get("roles", [])
            classes = data.get("classes", [])
            exams = data.get("exams", [])
            conn.execute(
                """
                INSERT OR REPLACE INTO users(username, password, roles, classes, exams, managed_by)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    username,
                    data.get("password", ""),
                    json.dumps(roles, ensure_ascii=False),
                    json.dumps(classes, ensure_ascii=False),
                    json.dumps(exams, ensure_ascii=False),
                    data.get("managed_by"),
                ),
            )
        conn.commit()


def _row_to_user(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "password": row["password"],
        "roles": json.loads(row["roles"]) if row["roles"] else [],
        "classes": json.loads(row["classes"]) if row["classes"] else [],
        "exams": json.loads(row["exams"]) if row["exams"] else [],
        "managed_by": row["managed_by"],
        "created_at": row["created_at"],
    }


def list_users() -> Dict[str, Dict[str, Any]]:
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT username, password, roles, classes, exams, managed_by, created_at FROM users"
        ).fetchall()
    return {row["username"]: _row_to_user(row) for row in rows}


def replace_users(users: Dict[str, Dict[str, Any]]) -> None:
    init_db()
    with get_connection() as conn:
        conn.execute("DELETE FROM users")
        for username, data in users.items():
            conn.execute(
                """
                INSERT OR REPLACE INTO users(username, password, roles, classes, exams, managed_by)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    username,
                    data.get("password", ""),
                    json.dumps(data.get("roles", []), ensure_ascii=False),
                    json.dumps(data.get("classes", []), ensure_ascii=False),
                    json.dumps(data.get("exams", []), ensure_ascii=False),
                    data.get("managed_by"),
                ),
            )
        conn.commit()


def get_user(username: str):
    init_db()
    with get_connection() as conn:
        row = conn.execute(
            "SELECT username, password, roles, classes, exams, managed_by, created_at FROM users WHERE username=?",
            (username,),
        ).fetchone()
    if row is None:
        return None
    user = _row_to_user(row)
    user["username"] = row["username"]
    return user


def user_exists(username: str) -> bool:
    return get_user(username) is not None


def create_user(username: str, password_hash: str, roles, classes=None, exams=None, managed_by=None):
    init_db()
    if classes is None:
        classes = []
    if exams is None:
        exams = []
    with get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO users(username, password, roles, classes, exams, managed_by)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                username,
                password_hash,
                json.dumps(list(roles), ensure_ascii=False),
                json.dumps(list(classes), ensure_ascii=False),
                json.dumps(list(exams), ensure_ascii=False),
                managed_by,
            ),
        )
        conn.commit()


def delete_user(username: str) -> None:
    init_db()
    with get_connection() as conn:
        conn.execute("DELETE FROM users WHERE username=?", (username,))
        conn.commit()
