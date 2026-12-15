# 项目专属 AI 协作纪律 (AGENTS.md)

本项目为基于 PySide6 的桌面应用，代码位于 `src` 目录。请严格遵守以下规矩：

## 一、编辑纪律：禁止死磕 edit
1. 任何 `edit` 之前，必须先 `read` 目标函数/代码块，拿到当前真实内容，不许凭记忆或推测构造 `old_string`。
2. `old_string` 只保留 3~5 行，且必须在文件中唯一；缩进、引号、行尾必须与文件完全一致。
3. 一次 `edit` 只改一处，改完立即说明改了哪个文件、哪几行。
4. **如果 `edit` 连续失败 2 次，必须立刻停止使用 `edit`！** 改为使用 `write` 全量重写整个文件，或者直接把修改后的代码块发给我手动粘贴。
5. 如果使用 `write` 全量重写，**重写前必须完整 read 全文**，逐段保留所有未改动内容，不许顺手重构、不许改 objectName、不许动信号槽。

## 一之二、编码纪律：中文文件绝不用 PowerShell 做文本替换（事故条款）

> 真实事故：2026-12 用 PowerShell `-replace` 批量改 `main_window.py`，PowerShell 把 UTF-8 中文按 GBK 往返处理，
> 导致 546 行中文被替换成 `\ufffd`/`\ue11d`/`\u20ac`/`?`（**不可逆丢失**）、字符串字面量被截断、文件从 270KB 膨胀到 300KB、
> **语法损坏到无法编译**，最终只能 `git checkout` 回滚并重做两三千行改动。

**铁律**（本项目所有中文源文件、含中文的 README/md/json/qss 均适用）：

1. **禁止**用 `PowerShell -replace` / `Set-Content` / `Get-Content | Set-Content` / `-Encoding` 默认值等任何方式对含中文的文件做批量文本替换或重写。
2. **允许**的编辑手段只有三种：
   - `edit` 工具（最小差异替换）；
   - `write` 工具（全量重写，遵循一.5）；
   - **Python 脚本**，且必须显式声明编码：`io.open(path, encoding='utf-8')` 读、`io.open(path,'w',encoding='utf-8',newline='\n')` 写。
3. **批量替换（>3 处）前必须先备份**：`Copy-Item <file> <file>.bak`，并在改动完成后确认无误再删备份。
4. 每完成一处批量编辑，**先验证编码、再验证逻辑**：
   - 编码检查：`suspicious = sum(1 for c in text if c=='\ufffd' or 0xE000<=ord(c)<=0xF8FF)`，必须为 **0**；
   - 语法检查：`python -m py_compile <file>` 必须通过；
   - 两者都过，才允许继续下一个改动。
5. **一旦发现文件出现 `\ufffd`/私用区字符或无法编译**：立即停止所有编辑，不要再尝试"修一修"，直接向用户报告损坏范围，并优先走 `git checkout -- <file>` 回滚（**不要**用损坏文件继续改）。
6. 在 Windows 中文环境里跑 Python 验证脚本时，**输出只用 ASCII 或先 `sys.stdout.reconfigure(encoding='utf-8')`**；否则 GBK 控制台会抛 `UnicodeEncodeError`，容易被误判成代码 bug。
7. **禁止用 PowerShell 命令行内联传中文参数**给 Python（如 `-c "print('中文')"`），中文会再次被编码破坏；改用把脚本写入 `.py` 文件再执行。

## 二、验证纪律：测试由用户自己跑
1. 每完成一步修改，**AI 不要自动运行测试**；由用户（我）手动执行 `pytest test_gui_smoke.py`，若涉及界面与存储交互，再跑 `test_gui_storage.py`。AI 只需在改完后说明改了哪些文件、建议我跑哪些测试。
2. 我跑完把失败信息给到你后，先读失败用例和相关代码，再改；不许为了过测试删测试或改断言。
3. 如果终端报错信息过长导致被截断，请读取对应的源码行，分析是缩进、括号不匹配还是缺少 import，不要瞎猜。

## 三、防死循环纪律
1. 请勿反复读取同一个长文件（例如超过 300 行的 `main_window.py`）。如果已经完整读过一遍，请基于上下文直接作答，不要为了“查漏补缺”反复从头读取，这会耗尽你的思考时间。
2. 遇到逻辑推演死循环时，立刻停止思考，直接向我汇报卡在哪里。

## 四、本项目专属约束
1. **只改** `src/main_window.py`、`src/style.qss`、`src/charts.py`、`src/font_setup.py`。
2. **禁止改动** `calculator.py`、`storage.py`、`report_generator.py`、`validators.py` 中的核心业务逻辑。
3. `style.qss` 只做增量优化，保留现有选择器结构，不许整表重写。
4. 中文字体统一走 `font_setup.py`，QSS 里不写死字体名。
5. 图表配色从 `style.qss` 提取主色，与界面同色系，主色不超过 3 个。
