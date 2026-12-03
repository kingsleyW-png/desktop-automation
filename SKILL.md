---
name: desktop-automation
description: 在 Windows 上执行桌面自动化任务时使用——控制鼠标（移动、点击、双击、右键、拖拽、滚轮）、键盘文字输入（API 直接写入、剪贴板粘贴、模拟按键）、读取屏幕与鼠标状态、窗口枚举与控件文本读取、剪贴板读写、截图、只读扫描目录、系统资源查看、安全删除文件到回收站，以及启动需要跨命令存活的 GUI 程序。当用户说"你来操作""你来弄""你直接操作""帮我操作电脑"，或要求"控制鼠标/键盘操作桌面""自动打字/输入文字""自动化点击""批量整理文件""监控进程""GUI 程序打开后意外退出"或任何本地桌面自动化场景时，应加载本技能。这是用户指定的快速触发词，无需重复说明即可执行。
agent_created: true
---

# Desktop Automation

## Overview

提供一组安全优先的 Windows 桌面自动化脚本，已在实际环境中验证通过。涵盖鼠标控制、文件只读扫描、剪贴板、截图、系统信息与回收站安全删除，并解决了"GUI 程序随命令结束被回收"的环境限制。

## 环境准备

脚本依赖 Python 包：`pyautogui`、`pyperclip`、`Pillow`、`psutil`、`openpyxl`、`watchdog`、`requests`、`send2trash`。

在项目内创建独立虚拟环境（不污染系统 Python，无需管理员权限）：

```bash
python -m venv .venv
.venv/Scripts/pip install pyautogui pyperclip Pillow psutil openpyxl watchdog requests send2trash
```

所有命令均使用 `.venv/Scripts/python` 执行。

## 可用脚本

三个脚本位于 `scripts/`：`desktop_automation.py`（统一入口与基础工具）、`mouse_controller.py`（鼠标控制）、`detached_launcher.py`（独立进程启动与检查）。

### 鼠标控制

```bash
.venv/Scripts/python scripts/mouse_controller.py position
.venv/Scripts/python scripts/mouse_controller.py size
.venv/Scripts/python scripts/mouse_controller.py move 100 200 [--dry-run]
.venv/Scripts/python scripts/mouse_controller.py click [x] [y] [--dry-run]
.venv/Scripts/python scripts/mouse_controller.py doubleclick [x] [y] [--dry-run]
.venv/Scripts/python scripts/mouse_controller.py rightclick [x] [y] [--dry-run]
.venv/Scripts/python scripts/mouse_controller.py drag 100 200 300 400 [--dry-run]
.venv/Scripts/python scripts/mouse_controller.py scroll 5 [--dry-run]
```

也可经统一入口调用：`desktop_automation.py mouse <命令> [参数]`。

安全机制：鼠标移到屏幕左上角 (0,0) 触发 Failsafe 立即中止；`--dry-run` 只预览不执行；坐标越界拒绝；滚轮限幅 -100 至 100。

执行真实鼠标操作前，先用 `position` 记录原位置，操作后用 `move` 还原，避免干扰用户桌面。涉及点击应用时，先用 Windows API 将目标窗口置前，再点击，防止误触其他窗口。

### 键盘文字输入

模块 `scripts/keyboard_input.py`。提供三种打字方式，可靠性按以下顺序递减：

```bash
.venv/Scripts/python scripts/keyboard_input.py list                       # 列出窗口标题
.venv/Scripts/python scripts/keyboard_input.py api <窗口关键字> <文本>      # API 直接写入（推荐）
.venv/Scripts/python scripts/keyboard_input.py read <窗口关键字>           # 读取控件文本（只读验证）
.venv/Scripts/python scripts/keyboard_input.py paste <文本>               # 剪贴板粘贴
.venv/Scripts/python scripts/keyboard_input.py keys <文本>                # 模拟按键
```

关键实测结论（必须遵守）：
- **默认规则：所有文字输入优先使用 API 直接写入（`api`），无需考虑窗口焦点。** 这是用户明确指定的长期规则。
- **API 直接写入（`api`）**：通过 Windows `WM_SETTEXT` 直接写控件文本，不依赖窗口焦点，支持中文，稳定可靠。注意它会**整体替换**控件原有文本，而非追加。
- **模拟按键（`keys`）在当前环境不可靠**：焦点竞争激烈时键盘事件会发给错误窗口（如 WorkBuddy 自身），实测写入目标记事本后文本为空。仅在必须触发按键事件（快捷键、游戏输入、不支持 WM_SETTEXT 的控件）时才使用，并先确认目标焦点。
- **Chromium / 浏览器地址栏例外**：Chrome、Edge 等浏览器的地址栏是 Chromium 自绘控件，不是标准 Win32 Edit，`api` 写入会返回"未找到 Edit 控件"。此时改用剪贴板粘贴流程：`SetForegroundWindow` → 鼠标点击地址栏 → `Ctrl+A` → 剪贴板写 URL → `Ctrl+V` → `Enter`。已实测此流程可完成真实网页导航。
- **登录优先用 Google**：遇到任何提供 "Continue with Google" 的登录页，一律先用鼠标点击该按钮走 Google 账号登录，不手动输入用户名密码。已实测此流程可完成 GitHub 登录（Google 账号已登录 Chrome 时，选择账号即可）。GitHub 登录可能触发设备验证（GitHub Mobile 或邮箱验证码），此步骤需用户本人完成，不可代劳。
- **Windows 文件对话框多文件路径**：用 `api` 向"打开"对话框的文件名框写入多个路径时，必须用**单反斜杠**（`D:\dir\file`）。若经 bash 构造路径，双反斜杠（`D:\\dir`）会被 Windows 判为"文件名无效"。稳妥做法：用 Python `pathlib` 生成路径字符串后直接传给 `api_write`，不经过 shell 转义。路径间用空格分隔，每个路径用双引号包裹。已实测此方式一次选中 11 个文件上传成功。
- **剪贴板粘贴（`paste`）**支持中文，但依赖目标窗口焦点，仅作为 API 不可用时的备选。
- 验证写入结果用 `read`（`WM_GETTEXT`），比截图更可靠——截图时焦点可能被 WorkBuddy 抢走，导致画面不是目标窗口。

API 写入流程：枚举窗口找标题匹配 → 查找 Edit 子窗口 → `SendMessageW(WM_SETTEXT)` → 用 `WM_GETTEXT` 读回确认。

### 基础工具

```bash
.venv/Scripts/python scripts/desktop_automation.py scan <目录> [--ext .txt .log]
.venv/Scripts/python scripts/desktop_automation.py screenshot <输出路径>
.venv/Scripts/python scripts/desktop_automation.py clip-get
.venv/Scripts/python scripts/desktop_automation.py clip-set "文本"
.venv/Scripts/python scripts/desktop_automation.py sysinfo
.venv/Scripts/python scripts/desktop_automation.py trash <文件...> --yes
```

`scan` 为只读，输出路径、大小、修改时间。`trash` 需 `--yes` 显式确认，拒绝删除目录，单批不超过 10 项，文件进入回收站而非永久删除。

## GUI 程序意外退出的处理

**必须遵守**：用普通命令启动记事本等 GUI 程序，命令结束时程序会被执行环境一并回收。已验证 `DETACHED_PROCESS` 标志与 explorer 中转均无效；当前进程不在 Job Object 中。

解决方案是用工具的后台任务方式托管启动进程，可跨命令持续存活：

```bash
# 用 run_in_background=true 启动，保持进程存活
.venv/Scripts/python -c "import subprocess; p=subprocess.Popen(['notepad.exe']); p.wait()"

# 跨命令只读检查存活状态
.venv/Scripts/python scripts/detached_launcher.py check notepad.exe
```

## 安全边界

- 个人目录（桌面、下载、文档、主目录）的扫描只读，不执行移动/重命名/删除。
- 删除操作优先进回收站，需显式确认，小批量（≤10），绝不递归删除个人目录或系统目录。
- 任何部署、上线、发布操作，执行前必须先获得用户明确同意。
- 高风险操作前先用加粗文字警告并列出受影响文件，取得确认后执行。

## 验证记录

2026-12-03 实测通过：坐标查询、真实移动与还原、点击、dry-run、边界校验、统一入口转发；闭环验证——启动记事本 → 鼠标点击编辑区 → 键盘输入 → 截图确认文字出现；GUI 进程跨命令存活方案已验证；键盘输入三方式对比——模拟按键失败（文本为空）、剪贴板粘贴成功、API 直接写入成功，API 写入后读回一致；网页操作闭环——启动 Chrome → 鼠标点击地址栏 → 剪贴板粘贴 URL → 回车导航到 example.com → 鼠标点击页面链接跳转到 IANA Example Domains，两次跳转均通过窗口标题与截图确认。
