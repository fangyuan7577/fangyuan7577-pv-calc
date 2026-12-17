# 贡献指南（Contributing）

感谢关注「光伏项目收益测算器」。本项目定位为**售前快速估算工具**（详见 README 顶部定位声明）。

## 开发环境

```bash
git clone https://github.com/fangyuan7577/fangyuan7577-pv-calc.git
cd fangyuan7577-pv-calc
python -m venv .venv
.venv\Scripts\activate            # Windows
pip install -r src/requirements-lock.txt -r src/requirements-dev.txt
```

## 运行与测试

```bash
# 运行
cd src
..\.venv\Scripts\python.exe main_window.py

# 测试（离屏，无需真实桌面）
set QT_QPA_PLATFORM=offscreen
cd src
..\.venv\Scripts\python.exe -m pytest -q
```

> 提交前请确保 `pytest` 全绿；CI 会自动跑测试，未通过不会打包发布。

## 目录结构

| 路径 | 说明 |
|---|---|
| `src/calculator.py` | 财务模型（发电量/衰减/IRR/NPV/LCOE 等）—— **核心，改动需谨慎** |
| `src/solar_model.py` | 光伏物理（NOCT 温度、削峰、损失瀑布） |
| `src/load_storage.py` | 光储逐时能量流与年化 |
| `src/montecarlo.py` | 蒙特卡洛风险模拟 |
| `src/main_window.py` | PySide6 界面 |
| `src/pricing_data.json` | 电价数据（省级燃煤基准价）|
| `docs/FORMULAS.md` | 公式 ↔ 源码 ↔ 测试 追溯表 |
| `releases/<tag>.md` | 各版本 Release 正文（CI 发布用）|
| `AGENTS.md` | AI 协作与本项目编辑纪律 |

## 代码规范

- **中文源文件禁止用 PowerShell 做文本替换/重写**（会造成编码损坏，详见 AGENTS.md）。请用编辑器或 Python 显式 UTF-8 读写。
- 核心财务公式只在 `calculator.py` 实现，UI 不写财务公式。
- 修改任一公式后，请同步更新 `docs/FORMULAS.md` 与对应测试。
- 新增计算逻辑请附带单元测试。

## 提交与发版

- 提交信息建议用约定式前缀：`feat:` / `fix:` / `docs:` / `test:` / `chore:` / `build:` / `ci:`。
- 发版流程：升版本（`bump_version.py <x.y.z>`）→ 更新 `releases/<tag>.md` 与 CHANGELOG → 打 `v*` 标签推送，CI 自动构建并发布 Release。

## 报告问题

请使用 Issue 模板，附上：复现步骤、参数、`app.log`（与 projects.db 同级）、截图（如有）。
