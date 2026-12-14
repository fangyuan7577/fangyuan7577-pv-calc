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

# 3. 精确收集 PySide6（瘦身关键）。
#    旧写法 collect_all('PySide6') 会把 WebEngine(154MB)/QML/Quick/Designer/Pdf
#    等完全用不到的大 DLL 全部打进包里，导致 exe 体积巨大。
#    本程序只用 QtCore / QtGui / QtWidgets（matplotlib 的 qtagg 后端也只依赖这三个），
#    因此只收集这三个模块及其依赖，其余巨型模块在 excludes 中显式排除。
pyside_datas, pyside_binaries, pyside_hiddenimports = collect_all('PySide6.QtCore')
d2, b2, h2 = collect_all('PySide6.QtGui')
pyside_datas += d2; pyside_binaries += b2; pyside_hiddenimports += h2
d3, b3, h3 = collect_all('PySide6.QtWidgets')
pyside_datas += d3; pyside_binaries += b3; pyside_hiddenimports += h3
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
        'PySide6.QtQuick3D',
        'PySide6.QtQuickControls2',
        'PySide6.QtQuickTest',
        'PySide6.QtQuickWidgets',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebEngineQuick',
        'PySide6.QtWebChannel',
        'PySide6.QtWebSockets',
        'PySide6.Qt3DCore',
        'PySide6.Qt3DRender',
        'PySide6.Qt3DAnimation',
        'PySide6.Qt3DExtras',
        'PySide6.Qt3DInput',
        'PySide6.Qt3DLogic',
        'PySide6.QtDesigner',
        'PySide6.QtUiTools',
        'PySide6.QtHelp',
        'PySide6.QtTest',
        'PySide6.QtMultimedia',
        'PySide6.QtMultimediaWidgets',
        'PySide6.QtSpatialAudio',
        'PySide6.QtCharts',
        'PySide6.QtDataVisualization',
        'PySide6.QtGraphs',
        'PySide6.QtGraphsWidgets',
        'PySide6.QtPdf',
        'PySide6.QtPdfWidgets',
        'PySide6.QtSql',
        'PySide6.QtNetworkAuth',
        'PySide6.QtLocation',
        'PySide6.QtBluetooth',
        'PySide6.QtNfc',
        'PySide6.QtSensors',
        'PySide6.QtSerialPort',
        'PySide6.QtSerialBus',
        'PySide6.QtRemoteObjects',
        'PySide6.QtScxml',
        'PySide6.QtStateMachine',
        'PySide6.QtTextToSpeech',
        'PySide6.QtHttpServer',
        # 说明：QtNetwork / QtPositioning / QtOpenGL / QtOpenGLWidgets 不排除，
        # 因为 QtWidgets/matplotlib 在部分平台可能间接需要它们，保守保留以防崩溃。
        # 其他 GUI/重型库
        'tkinter',
        'PyQt5',
        'PyQt6',
        'PySide2',
        'scipy',
        'pandas',
        # matplotlib 用不到的可选后端（保留 Agg / qtagg 必需项）
        'matplotlib.backends.backend_webagg',
        'matplotlib.backends.backend_webagg_core',
        'matplotlib.backends.backend_gtk3',
        'matplotlib.backends.backend_gtk3agg',
        'matplotlib.backends.backend_gtk4',
        'matplotlib.backends.backend_gtk4agg',
        'matplotlib.backends.backend_tkagg',
        'matplotlib.backends.backend_wx',
        'matplotlib.backends.backend_wxagg',
        'matplotlib.backends.backend_nbagg',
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
