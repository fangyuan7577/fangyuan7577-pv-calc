# pyinstaller.spec
# -*- mode: python ; coding: utf-8 -*-

import os
import sys
from PyInstaller.utils.hooks import (
    collect_data_files, collect_submodules, collect_all,
)

# 以 spec 文件所在目录为基准解析资源路径，避免依赖调用时的当前工作目录
SPEC_DIR = os.path.abspath(SPECPATH if 'SPECPATH' in globals() else os.getcwd())
ICON_PATH = os.path.join(SPEC_DIR, 'assets', 'pv-calc.ico')

# 1. 强制收集 Matplotlib 的全部数据文件（字体、样式、matplotlibrc 等）
# 这是防止打包后图表变方块或报错的关键
datas = collect_data_files('matplotlib')

# 2. 手动添加 QSS 样式表和电价 JSON 数据
# 打包后会被放到 _MEIPASS/src/ 下（与 resource_path 的 _MEIPASS/src 对齐）
datas += [
    ('src/style.qss', 'src'),
    ('src/style_dark.qss', 'src'),
    ('src/pricing_data.json', 'src'),
    # 窗口图标：运行时通过 _MEIPASS/assets 读取，用于标题栏与任务栏
    ('assets/pv-calc.ico', 'assets'),
    ('assets/pv-calc.png', 'assets'),
]

# 3. 关键修复：彻底收集 PySide6 的二进制、数据与子模块。
#    PySide6 的 Qt DLL / 插件（platforms/qwindows.dll 等）是二进制而非纯 Python，
#    仅靠 hiddenimports 不足以打包，必须 collect_all，否则运行时报
#    ModuleNotFoundError: No module named 'PySide6'。
pyside_datas, pyside_binaries, pyside_hiddenimports = collect_all('PySide6')
datas += pyside_datas
binaries = pyside_binaries

# 3.1 关键修复：numpy 2.x 的子模块（如 numpy._core._exceptions）不会被 PyInstaller
#     自动扫描到，导致打包后 ImportError: No module named 'numpy._core._exceptions'。
#     用 collect_all('numpy') 把 numpy 的数据、二进制与全部子模块一并收进来。
numpy_datas, numpy_binaries, numpy_hiddenimports = collect_all('numpy')
datas += numpy_datas
binaries += numpy_binaries

# 4. 隐藏导入：matplotlib 的 Qt 后端 + PySide6 核心模块
hiddenimports = collect_submodules('matplotlib.backends.backend_qtagg')
hiddenimports += collect_submodules('matplotlib.backends.backend_qt')
hiddenimports += pyside_hiddenimports
hiddenimports += numpy_hiddenimports
hiddenimports += [
    'PySide6.QtCore',
    'PySide6.QtGui',
    'PySide6.QtWidgets',
    'shiboken6',
    # Excel 批量处理依赖：openpyxl 走 et_xmlfile，显式收集避免打包后 ImportError
    'openpyxl',
    'openpyxl.styles',
    'openpyxl.utils',
    'et_xmlfile',
]

a = Analysis(
    ['src/main_window.py'],  # 入口脚本
    pathex=['src'],          # 让同目录模块（calculator/validators/prices…）可被解析
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 瘦身：排除确实没用到的 PySide6 巨型模块（绝不排除 PySide6 本体）
        'PySide6.QtQml',
        'PySide6.QtQuick',
        'PySide6.QtQuickWidgets',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebEngineQuick',
        'PySide6.Qt3DCore',
        'PySide6.Qt3DRender',
        'PySide6.Qt3DAnimation',
        'PySide6.QtDesigner',
        'PySide6.QtHelp',
        'PySide6.QtTest',
        'PySide6.QtMultimedia',
        'PySide6.QtMultimediaWidgets',
        'PySide6.QtSql',
        'PySide6.QtCharts',
        'PySide6.QtDataVisualization',
        'PySide6.QtPdf',
        'PySide6.QtPdfWidgets',
        # 其他 GUI/重型库
        'tkinter',
        'PyQt5',
        'PyQt6',
        'PySide2',
        'scipy',
        'pandas',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    noarchive=False,
)

# 5. PyInstaller 6.x 标准 onefile：PYZ 只吃 a.pure；
#    EXE 传 a.binaries / a.datas（不再有 a.zipfiles，也不再传 cipher）。
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='pv-calc',          # 生成的 exe 名称
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,               # 关闭 UPX：避免 Qt DLL 被压缩后加载失败 / 杀软误报
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,           # GUI 程序，不显示黑色控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON_PATH,          # 应用图标（与桌面快捷方式同源，按 spec 目录解析）
    version=os.path.join(SPEC_DIR, 'version_info.txt'),  # Windows 版本资源
)
