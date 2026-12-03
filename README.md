# 光伏项目收益测算器

一个基于 Python + PySide6 写的桌面小工具。用来算光伏发电量、收益、回收期和 IRR，顺便画个图、导个表。

## 功能
- 输入参数自动算结果（改数字图表会实时变）
- Matplotlib 画发电量和现金流图表
- SQLite 保存历史项目
- 导出 CSV 和 HTML 报告

## 怎么跑
```bash
pip install -r requirements-lock.txt
python main_window.py
