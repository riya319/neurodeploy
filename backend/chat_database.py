from contextlib import contextmanager
from pathlib import Path
import json
import sqlite3

DB_PATH = Path(__file__).resolve().parent / "repomind_chats.db"


@contextmanager
def get_connection():
    """Yield a SQLite connection with foreign keys enabled, committing and closing safely."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize_database():
    """Create the conversations and messages tables if they do not exist."""
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                repo_url TEXT NOT NULL,
                repo_name TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT 'New Chat',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sources TEXT NOT NULL DEFAULT '[]',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_messages_conversation_id
            ON messages(conversation_id)
            """
        )


def create_conversation(repo_url, repo_name, title="New Chat"):
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO conversations (repo_url, repo_name, title)
            VALUES (?, ?, ?)
            """,
            (repo_url, repo_name, title),
        )
        return cursor.lastrowid


def get_conversations():
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM conversations
            ORDER BY updated_at DESC, id DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]


def get_conversation(conversation_id):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        return dict(row) if row else None


def get_messages(conversation_id):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE conversation_id = ?
            ORDER BY created_at ASC, id ASC
            """,
            (conversation_id,),
        ).fetchall()

        messages = []
        for row in rows:
            message = dict(row)
            try:
                message["sources"] = json.loads(message["sources"] or "[]")
            except json.JSONDecodeError:
                message["sources"] = []
            messages.append(message)

        return messages


def save_message(conversation_id, role, content, sources=None):
    with get_connection() as conn:
        exists = conn.execute(
            "SELECT id FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()

        if not exists:
            return False

        conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content, sources)
            VALUES (?, ?, ?, ?)
            """,
            (conversation_id, role, content, json.dumps(sources or [])),
        )

        conn.execute(
            """
            UPDATE conversations
            SET updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (conversation_id,),
        )

        return True


def delete_conversation(conversation_id):
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM conversations WHERE id = ?",
            (conversation_id,),
        )
        return cursor.rowcount > 0
