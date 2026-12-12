# pyinstaller.spec
# -*- mode: python ; coding: utf-8 -*-

import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None

# 1. 强制收集 Matplotlib 的全部数据文件（字体、样式、matplotlibrc 等）
# 这是防止打包后图表变方块或报错的关键
datas = collect_data_files('matplotlib')

# 2. 手动添加你的 QSS 样式表和电价 JSON 数据
# 假设它们在 src 目录下，打包后会被放到 _MEIPASS/src/ 下
datas += [
    ('src/style.qss', 'src'),
    ('src/style_dark.qss', 'src'),
    ('src/pricing_data.json', 'src'),
]

# 3. 隐藏导入，防止 PyInstaller 静态分析遗漏动态导入的模块
hiddenimports = collect_submodules('matplotlib.backends.backend_qtagg')
hiddenimports += [
    'PySide6.QtCore',
    'PySide6.QtGui',
    'PySide6.QtWidgets',
]

a = Analysis(
    ['src/main_window.py'],  # 你的入口脚本
    pathex=['src'],          # 加入 src 搜索路径，确保能解析 calculator/validators 等同目录模块
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 4. 极致瘦身：排除 PySide6 中你没用到的巨型模块
        'PySide6.QtQml',
        'PySide6.QtQuick',
        'PySide6.QtQuickWidgets',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.Qt3DCore',
        'PySide6.Qt3DRender',
        'PySide6.QtDesigner',
        'PySide6.QtHelp',
        'PySide6.QtTest',
        'PySide6.QtMultimedia',
        'PySide6.QtSql',
        'PySide6.QtCharts',
        'PySide6.QtDataVisualization',
        # 排除其他可能被误引入的 GUI 库和重型库
        'tkinter',
        'PyQt5',
        'PyQt6',
        'PySide2',
        'scipy',
        'pandas',
        'PIL',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='pv-calc',  # 生成的 exe 名称
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,        # 启用 UPX 压缩，进一步减小体积
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,   # GUI 程序，不显示黑色控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,       # 如果有图标，可以加上图标路径，如 'src/icon.ico'
)
