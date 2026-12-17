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

# 1. 收集 Matplotlib 数据文件（matplotlibrc / 字体 / 样式等），并做瘦身过滤。
#    collect_data_files 返回逐文件的 (src, dest) 列表，dest 形如
#    'matplotlib/mpl-data/fonts/ttf'。运行时用不到的整类直接丢掉：
#      - mpl-data/sample_data   示例数据（0.5MB）
#      - mpl-data/images        工具栏图标（本项目无交互工具栏，0.16MB）
#      - fonts/afm             仅 PostScript 输出用（0.74MB）
#      - fonts/pdfcorefonts    仅 PDF 输出用（0.62MB）
#      - fonts/ttf 除 DejaVuSans.ttf 外的 39 个字体（约 6.0MB）
#        （程序强制使用中文字体，DejaVuSans 仅作 matplotlib 默认回退，
#          负责数字/符号/坐标轴，必须保留）
_KEEP_TTF = {'dejavusans.ttf'}
_DROP_PREFIXES = (
    'matplotlib/mpl-data/sample_data',
    'matplotlib/mpl-data/images',
    'matplotlib/mpl-data/fonts/afm',
    'matplotlib/mpl-data/fonts/pdfcorefonts',
)


def _keep_mpl_data(entry):
    """按目标路径过滤 matplotlib 数据文件；True 表示保留。"""
    import os as _os
    dest = (entry[1] or '').replace('\\', '/').lower()
    for pref in _DROP_PREFIXES:
        if dest.startswith(pref):
            return False
    # ttf 字体只留 DejaVuSans（其它字重/字族用不到）
    if dest.endswith('/mpl-data/fonts/ttf'):
        base = _os.path.basename((entry[0] or '').replace('\\', '/')).lower()
        return base in _KEEP_TTF
    return True


_mpl_all = collect_data_files('matplotlib')
datas = [e for e in _mpl_all if _keep_mpl_data(e)]
print('[spec] matplotlib datas: %d -> %d entries' % (len(_mpl_all), len(datas)))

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

# 3.0 瘦身：PySide6 的 DLL/插件由 PyInstaller 的 PySide6 hook 在 Analysis 阶段自动收集，
#     在 spec 变量阶段改 binaries 改不动它；因此统一在 Analysis 之后过滤 a.binaries（见第 6 节）。

datas += pyside_datas
binaries = pyside_binaries

# 3.1 关键修复：numpy 2.x 的子模块（如 numpy._core._exceptions）不会被 PyInstaller
#     自动扫描到，导致打包后 ImportError: No module named 'numpy._core._exceptions'。
#     用 collect_all('numpy') 把 numpy 的数据、二进制与全部子模块一并收进来。
numpy_datas, numpy_binaries, numpy_hiddenimports = collect_all('numpy')
datas += numpy_datas
binaries += numpy_binaries

# 3.2 PIL AVIF 解码器（7.5MB）的剔除同样放在 Analysis 之后（见第 6 节），
#     因为它由 PIL hook 在 Analysis 阶段收集。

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
        # 瘦身：测试代码与示例数据运行时用不到
        'matplotlib.tests',
        'matplotlib.testing',
        'matplotlib.backends.backend_qt5agg',   # 本项目用 PySide6/qtagg，不需要 PyQt5 后端
        'matplotlib.backends.backend_qt4agg',
        'matplotlib.backends.backend_pdf',      # 只保存 PNG，不需要 PDF 后端
        'matplotlib.backends.backend_svg',
        'matplotlib.backends.backend_ps',
        'matplotlib.backends.backend_cairo',
        # 可选/无关依赖
        'IPython',
        'jupyter',
        'notebook',
        'pytest',
        'PIL.ImageQt',                          # PIL 的 Qt 桥接（本项目不用）
        'setuptools',
        'pkg_resources',                        # 若被依赖会导致启动变慢
        'lib2to3',
        'unittest2',
        'numpy.f2py',                           # Fortran 接口，纯运行不需要
        'numpy.testing',
        'numpy.distutils',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    noarchive=False,
)

# 6. 瘦身（在 Analysis 之后，对 hook 已收集的 a.binaries / a.datas 统一过滤）：
#    剔除本程序完全用不到的 Qt 模块 DLL/插件与 PIL AVIF 解码器。
#    - 不用 QML/Quick/PDF/虚拟键盘（界面纯 QWidget + matplotlib）
#    - 图片/二维码仅用 PNG/JPEG，不用 AVIF
#    保守保留 opengl32sw.dll（软件 OpenGL 回退，无 GPU 机器可能依赖）与 Qt6Network。
import os as _os6

_DROP_DLL_KEYWORDS = (
    'qt6quick', 'qt6qml', 'qt6pdf', 'qt6virtualkeyboard',
    'qtvirtualkeyboardplugin', 'qtvkb', 'qpdf',
)
_DROP_EXACT_BASE = {'_avif.cp313-win_amd64.pyd'}


def _keep_binary6(entry):
    src = (entry[0] or '').replace('\\', '/').lower()
    dest = (entry[1] or '').replace('\\', '/').lower()
    base = _os6.path.basename(src)
    if '/qml/' in dest or '/translations/' in dest:
        return False
    if base in _DROP_EXACT_BASE or '_avif' in base:
        return False
    if '.pyd' in base or '.dll' in base:
        for kw in _DROP_DLL_KEYWORDS:
            if kw in base:
                return False
    return True


_b6 = len(a.binaries)
a.binaries = [e for e in a.binaries if _keep_binary6(e)]
print('[spec] a.binaries filtered: %d -> %d' % (_b6, len(a.binaries)))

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
