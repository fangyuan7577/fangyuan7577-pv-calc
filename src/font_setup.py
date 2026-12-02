
# font_setup.py
import matplotlib
from matplotlib import font_manager
CANDIDATES = [
    "Microsoft YaHei",      # Windows
    "SimHei",               # Windows 常见
    "Noto Sans CJK SC",     # Linux 装 fonts-noto-cjk 后
    "WenQuanYi Micro Hei",  # Linux 备选
]
def setup_chinese_font() -> str | None:
    """成功返回选中的字体名，失败返回 None。调用方决定是否降级。"""
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in CANDIDATES:
        if name in available:
            matplotlib.rcParams["font.sans-serif"] = [name]
            matplotlib.rcParams["axes.unicode_minus"] = False
            return name
    return None