import os
import sqlite3
import sys
from pathlib import Path


def _default_db_path() -> Path:
    """
    开发环境：项目根目录下的 data/ 子文件夹（集中存放历史库/草稿/预设等运行数据）
    打包后(frozen)：Windows 用 %APPDATA%\\光伏测算器\\projects.db
                    Linux 用 ~/.local/share/光伏测算器/projects.db
    """
    if getattr(sys, "frozen", False):
        base = os.environ.get("APPDATA")
        base = Path(base) if base else Path.home() / ".local" / "share"
        d = base / "光伏测算器"
    else:
        # __file__ 在 src/ 下，项目根 = 上一级；运行数据统一放 <项目根>/data
        d = Path(__file__).resolve().parent.parent / "data"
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


def rename_project(project_id: int, new_name: str,
                   db_path: Path | str = DB_PATH) -> bool:
    """重命名历史项目；项目不存在返回 False，成功返回 True。

    new_name 会被去除首尾空白；空名视为非法，抛 ValueError 由调用方提示。
    """
    name = (new_name or "").strip()
    if not name:
        raise ValueError("项目名称不能为空")
    with _connect(db_path) as con:
        cur = con.execute(
            "UPDATE projects SET name = ? WHERE id = ?", (name, project_id))
        return cur.rowcount > 0


def backup_database(dest_path: Path | str, db_path: Path | str = DB_PATH) -> Path:
    """把当前数据库完整备份到 dest_path。

    使用 sqlite3 官方 backup API（而非直接 copy 文件），
    能保证在数据库被占用/存在日志时仍得到一致快照。
    """
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    src_con = sqlite3.connect(str(db_path))
    try:
        dst_con = sqlite3.connect(str(dest))
        try:
            src_con.backup(dst_con)  # 内容从 src 复制进 dst
        finally:
            dst_con.close()
    finally:
        src_con.close()
    return dest


def restore_database(src_path: Path | str, db_path: Path | str = DB_PATH) -> bool:
    """用备份文件 src_path 覆盖当前数据库 db_path。

    先校验备份文件是合法 SQLite 且含 projects 表，再用 backup API 反向覆盖，
    失败时抛异常由调用方提示。成功返回 True。
    """
    src = Path(src_path)
    if not src.exists():
        raise FileNotFoundError(f"备份文件不存在：{src}")

    src_con = sqlite3.connect(str(src))
    try:
        tables = {row[0] for row in src_con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "projects" not in tables:
            raise ValueError("所选文件不是有效的项目数据库（缺少 projects 表）")
        dst_con = sqlite3.connect(str(db_path))
        try:
            src_con.backup(dst_con)  # 用备份内容覆盖当前库
        finally:
            dst_con.close()
    finally:
        src_con.close()
    return True
