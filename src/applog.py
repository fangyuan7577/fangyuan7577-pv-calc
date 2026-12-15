"""applog.py —— 轻量工程日志（写到 app.log，便于排查问题与后续维护）。

设计原则：
- 绝不因为日志失败而影响主流程：所有写日志操作都被包裹，异常静默忽略；
- 日志位置与 projects.db / draft.json 同级（开发环境在 src 目录，打包后在
  用户数据目录），便于用户导出反馈；
- 只记录关键事件：启动、联网取数、模拟开始/结束、参数异常、未捕获异常。

用法：
    from applog import get_logger, setup_logging, install_excepthook
    setup_logging(Path("app.log"))
    log = get_logger()
    log.info("...")
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

_LOGGER_NAME = "pvcalc"
_configured_path: Path | None = None


def setup_logging(path: str | Path, level: int = logging.INFO,
                  max_bytes: int = 1024 * 1024, backup_count: int = 3) -> bool:
    """初始化文件日志（滚动写入）。重复调用只生效一次。返回是否成功。"""
    global _configured_path
    try:
        p = Path(path)
        if _configured_path is not None and _configured_path == p:
            return True
        p.parent.mkdir(parents=True, exist_ok=True)

        from logging.handlers import RotatingFileHandler

        logger = logging.getLogger(_LOGGER_NAME)
        logger.setLevel(level)
        # 清掉旧的文件 handler，避免重复写同一文件
        for h in list(logger.handlers):
            if isinstance(h, RotatingFileHandler):
                logger.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
        fh = RotatingFileHandler(str(p), maxBytes=max_bytes,
                                 backupCount=backup_count, encoding="utf-8")
        fh.setLevel(level)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(fh)
        logger.propagate = False
        _configured_path = p
        return True
    except Exception:
        return False


def get_logger() -> logging.Logger:
    """取日志器；未初始化时返回一个不落盘的 logger（调用安全）。"""
    return logging.getLogger(_LOGGER_NAME)


def install_excepthook(logger: logging.Logger | None = None):
    """安装全局未捕获异常钩子：异常写日志后仍走原始处理（保留控制台输出）。

    打包成 exe 后没有控制台，这一条是排查崩溃的关键。
    """
    log = logger or get_logger()
    prev = sys.excepthook

    def _hook(exc_type, exc_value, exc_tb):
        try:
            log.error("未捕获异常", exc_info=(exc_type, exc_value, exc_tb))
        except Exception:
            pass
        try:
            prev(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    sys.excepthook = _hook


def log_exception(logger: logging.Logger | None, msg: str):
    """在 except 块内调用：把当前异常连同堆栈写入日志。"""
    try:
        (logger or get_logger()).exception(msg)
    except Exception:
        pass