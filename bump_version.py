# bump_version.py —— 一键升版，避免「日志 4.1 / exe 属性 4.2.0.0」的版本漂移
#
# 版本号散落在两处必须同步：
#   1) src/main_window.py 的 APP_VERSION（界面标题、关于窗口、日志、检查更新都从它派生）
#   2) version_info.txt 的 filevers / prodvers / FileVersion / ProductVersion（exe 文件属性）
#
# 用法（在项目根目录执行）：
#   .\.venv\Scripts\python.exe bump_version.py 4.2.0
#   .\.venv\Scripts\python.exe bump_version.py --check     # 只检查两处是否一致
#
# 说明：
# - 只改版本号本身，不动其他字段；改前自动备份为 *.bak；
# - 显式 UTF-8 读写（见 AGENTS.md 一之二），绝不用 PowerShell 做中文文本替换；
# - 改完自动做编码体检 + 语法检查，任一不过即回滚并报错。
from __future__ import annotations

import argparse
import io
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAIN_PY = ROOT / "src" / "main_window.py"
VERSION_INFO = ROOT / "version_info.txt"

# Windows 中文控制台默认 GBK，中文输出会抛 UnicodeEncodeError（见 AGENTS.md 一之二.6）
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

_APP_RE = re.compile(r'^APP_VERSION = "(\d+\.\d+\.\d+)"$', re.MULTILINE)
_FILEVERS_RE = re.compile(r"filevers=\((\d+), (\d+), (\d+), (\d+)\)")
_PRODVERS_RE = re.compile(r"prodvers=\((\d+), (\d+), (\d+), (\d+)\)")
_FILEVER_RE = re.compile(r"StringStruct\('FileVersion', '(\d+\.\d+\.\d+\.\d+)'\)")
_PRODVER_RE = re.compile(r"StringStruct\('ProductVersion', '(\d+\.\d+\.\d+\.\d+)'\)")


def _read(path: Path) -> str:
    return io.open(path, encoding="utf-8").read()


def _write(path: Path, text: str) -> None:
    io.open(path, "w", encoding="utf-8", newline="\n").write(text)


def _suspicious(text: str) -> int:
    return sum(1 for c in text if c == "\ufffd" or 0xE000 <= ord(c) <= 0xF8FF)


def read_versions() -> dict:
    """读出两处版本号现状，用于检查一致性。"""
    main_text = _read(MAIN_PY)
    info_text = _read(VERSION_INFO)
    m_app = _APP_RE.search(main_text)
    m_fv = _FILEVERS_RE.search(info_text)
    m_pv = _PRODVERS_RE.search(info_text)
    m_f = _FILEVER_RE.search(info_text)
    m_p = _PRODVER_RE.search(info_text)
    return {
        "app_version": m_app.group(1) if m_app else None,
        "filevers": tuple(int(x) for x in m_fv.groups()) if m_fv else None,
        "prodvers": tuple(int(x) for x in m_pv.groups()) if m_pv else None,
        "FileVersion": m_f.group(1) if m_f else None,
        "ProductVersion": m_p.group(1) if m_p else None,
    }


def check() -> int:
    v = read_versions()
    missing = [k for k, val in v.items() if val is None]
    if missing:
        print("FAIL: 无法解析以下字段 ->", ", ".join(missing))
        return 1
    app = v["app_version"]
    quad = tuple(int(x) for x in app.split(".")) + (0,)
    ok = (v["filevers"] == quad and v["prodvers"] == quad
          and v["FileVersion"] == ".".join(map(str, quad))
          and v["ProductVersion"] == ".".join(map(str, quad)))
    print("APP_VERSION      =", app)
    print("version_info.txt =", v["FileVersion"], "/", v["ProductVersion"],
          "| filevers =", v["filevers"])
    if ok:
        print("OK: 两处版本号一致")
        return 0
    print("FAIL: 两处版本号不一致，请执行 bump_version.py <版本>")
    return 1


def bump(new_version: str) -> int:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", new_version)
    if not m:
        print("FAIL: 版本号必须是 X.Y.Z 三段数字，例如 4.2.0")
        return 2
    major, minor, patch = (int(x) for x in m.groups())
    quad = (major, minor, patch, 0)
    quad_txt = ", ".join(str(x) for x in quad)   # 保持原文件的「(4, 1, 0, 0)」格式
    dotted = ".".join(str(x) for x in quad)

    main_text = _read(MAIN_PY)
    info_text = _read(VERSION_INFO)

    if not _APP_RE.search(main_text):
        print("FAIL: 在 main_window.py 中找不到 APP_VERSION 行")
        return 1

    new_main = _APP_RE.sub(f'APP_VERSION = "{new_version}"', main_text, count=1)
    new_info = _FILEVERS_RE.sub(f"filevers=({quad_txt})", info_text)
    new_info = _PRODVERS_RE.sub(f"prodvers=({quad_txt})", new_info)
    new_info = _FILEVER_RE.sub(
        f"StringStruct('FileVersion', '{dotted}')", new_info)
    new_info = _PRODVER_RE.sub(
        f"StringStruct('ProductVersion', '{dotted}')", new_info)

    # 改前备份（AGENTS.md 一之二.3：批量替换前先备份）
    shutil.copy2(MAIN_PY, MAIN_PY.with_suffix(".py.bak"))
    shutil.copy2(VERSION_INFO, VERSION_INFO.with_suffix(".txt.bak"))

    _write(MAIN_PY, new_main)
    _write(VERSION_INFO, new_info)

    # 编码 + 语法双重校验，不过就回滚
    problems = []
    for p in (MAIN_PY, VERSION_INFO):
        t = _read(p)
        if _suspicious(t):
            problems.append(f"{p.name}: 出现替换符/私用区字符")
    import py_compile
    try:
        py_compile.compile(str(MAIN_PY), doraise=True)
    except Exception as e:                      # noqa: BLE001
        problems.append(f"main_window.py 编译失败: {e}")

    if problems:
        shutil.copy2(MAIN_PY.with_suffix(".py.bak"), MAIN_PY)
        shutil.copy2(VERSION_INFO.with_suffix(".txt.bak"), VERSION_INFO)
        print("FAIL: 校验不通过，已回滚到改前状态")
        for x in problems:
            print("  -", x)
        return 1

    print(f"OK: 已升版到 {new_version}（{dotted}）")
    print("  src/main_window.py  APP_VERSION")
    print("  version_info.txt    filevers / prodvers / FileVersion / ProductVersion")
    print("备份：src/main_window.py.bak、version_info.txt.bak（确认无误后可删除）")
    print()
    print("还需手动同步（脚本不碰，避免误伤正文）：")
    print(f"  - README.md 标题与 v{new_version.rsplit('.', 1)[0]} 更新说明段")
    print(f"  - releases/v{new_version.rsplit('.', 1)[0]}.md 发布说明")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="同步 APP_VERSION 与 version_info.txt")
    ap.add_argument("version", nargs="?", help="新版本号，形如 4.2.0")
    ap.add_argument("--check", action="store_true", help="只检查两处是否一致")
    args = ap.parse_args(argv)
    if args.check:
        return check()
    if not args.version:
        ap.print_help()
        return 2
    return bump(args.version)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))