
# 光伏项目收益测算器

## 开发环境
- Python 3.11
- Linux 无头测试：QT_QPA_PLATFORM=offscreen

## 安装
pip install -r requirements.txt
# Linux 容器还需：
apt-get install -y libegl1 libgl1 libxkbcommon0 libdbus-1-3 libxcb-cursor0

## 测试
pytest -v

## 运行 GUI（有显示环境时）
python main_window.py

## 打包（只能在 Windows 上执行，见 D7）
pyinstaller --onefile --windowed main_window.py