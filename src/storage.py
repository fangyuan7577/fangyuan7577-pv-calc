import os
import sqlite3
import sys
from pathlib import Path


def _default_db_path() -> Path:
    """
    开发环境：项目目录下 projects.db
    打包后(frozen)：Windows 用 %APPDATA%\\光伏测算器\\projects.db
                    Linux 用 ~/.local/share/光伏测算器/projects.db
    """
    if getattr(sys, "frozen", False):
        base = os.environ.get("APPDATA")
        base = Path(base) if base else Path.home() / ".local" / "share"
        d = base / "光伏测算器"
    else:
        d = Path(__file__).parent
    d.mkdir(parents=True, exist_ok=True)
    return d / "projects.db"


DB_PATH = _default_db_path()

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    capacity    REAL    NOT NULL,
    hours       REAL    NOT NULL,
    pr          REAL    NOT NULL,
    d1          REAL    NOT NULL,
    d2          REAL    NOT NULL,
    price       REAL    NOT NULL,
    investment  REAL    NOT NULL,
    opex        REAL    NOT NULL,
    years       INTEGER NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
"""

FIELDS = ["name", "capacity", "hours", "pr", "d1", "d2",
          "price", "investment", "opex", "years"]


def _connect(db_path: Path | str = DB_PATH) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    con.execute(SCHEMA)
    return con


def save_project(p: dict, db_path: Path | str = DB_PATH) -> int:
    missing = [f for f in FIELDS if f not in p]
    if missing:
        raise ValueError(f"缺少字段：{missing}")
    with _connect(db_path) as con:
        cur = con.execute(
            f"INSERT INTO projects ({','.join(FIELDS)}) "
            f"VALUES ({','.join('?' * len(FIELDS))})",
            [p[f] for f in FIELDS],
        )
        return cur.lastrowid


def list_projects(db_path: Path | str = DB_PATH) -> list[dict]:
    with _connect(db_path) as con:
        rows = con.execute(
            "SELECT id, name, created_at FROM projects ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def load_project(project_id: int, db_path: Path | str = DB_PATH) -> dict | None:
    with _connect(db_path) as con:
        row = con.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
    return dict(row) if row else None


def delete_project(project_id: int, db_path: Path | str = DB_PATH) -> bool:
    with _connect(db_path) as con:
        cur = con.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return cur.rowcount > 0