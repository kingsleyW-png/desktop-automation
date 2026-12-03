---
name: desktop-automation
description: 在 Windows 上执行桌面自动化任务时使用——控制鼠标（移动、点击、双击、右键、拖拽、滚轮）、键盘文字输入（API 直接写入、剪贴板粘贴、模拟按键）、读取屏幕与鼠标状态、窗口枚举与控件文本读取、剪贴板读写、截图、只读扫描目录、系统资源查看、安全删除文件到回收站，以及启动需要跨命令存活的 GUI 程序。当用户说"你来操作""你来弄""你直接操作""帮我操作电脑"，或要求"控制鼠标/键盘操作桌面""自动打字/输入文字""自动化点击""批量整理文件""监控进程""GUI 程序打开后意外退出"或任何本地桌面自动化场景时，应加载本技能。这是用户指定的快速触发词，无需重复说明即可执行。
agent_created: true
---

# Desktop Automation

## Overview

提供一组安全优先的 Windows 桌面自动化脚本，已在实际环境中验证通过。涵盖鼠标控制、文件只读扫描、剪贴板、截图、系统信息与回收站安全删除，并解决了"GUI 程序随命令结束被回收"的环境限制。

## Patch notes (2026-12-03)

本次补丁（P0 修复，高层级清单；细节见各脚本 docstring）：
- **回收站删除更严**：`trash` 拒绝符号链接；受保护目录（桌面/下载/文档/主目录）下的文件须 `--allow-protected` 才允许删除；删除前记录解析后的路径；新增 `--dry-run` 只列出将要删除的项，不实际删除。
- **扫描更稳**：`scan` 的 stat 失败文件记入 `skipped` 而不是让扫描崩溃；扩展名自动补前导点（`txt` 与 `.txt` 等价）；新增 `--limit`（默认 500）；明确为非递归（仅顶层文件）。
- **截图更严**：`screenshot` 只接受 png/jpg/bmp 后缀；新增 `--region x,y,w,h` 与 `--monitor`（显示器索引，尽力而为：仅做越界校验）。
- **系统信息修正**：`sysinfo` 的磁盘用量取主目录所在驱动器，不再写死 `/`。
- **剪贴板**：`clip-get` / `clip-set` 在剪贴板被锁或为空时返回 JSON 错误对象，而不是抛未处理异常。
- **鼠标转发**：统一入口经 subprocess 转发到同目录的 `mouse_controller.py`，并原样传递其退出码；鼠标坐标按多显示器虚拟屏幕校验，点击坐标须成对提供，移动后校验落点。
- **界面识别**：`parse_box` 拒绝负坐标与倒置 box；`highlight_row` 在多个候选段时取最长的段；`grid_centers` 按中位间距剔除离群点。
- **启动器更正**：`DETACHED_PROCESS` 标志经实验证明对跨命令存活无效，真正机制是宿主后台任务托管；`launch` 校验可执行文件是否存在、启动失败返回 JSON 错误、约 1 秒内轮询确认存活；`check` 新增 `--pid` 精确检查（返回 pid / create_time / exe）。
- **安装脚本**：`install.ps1` 无 `--force` 时不再删除已存在的目标目录，带 `--force` 时先备份再覆盖；复制全部文档（SKILL.md、README.md、TEST_REPORT.md）；要求 Python >= 3.10。

## 环境准备

脚本依赖 Python 包：`pyautogui`、`pyperclip`、`Pillow`、`psutil`、`openpyxl`、`watchdog`、`requests`、`send2trash`。

在项目内创建独立虚拟环境（不污染系统 Python，无需管理员权限）：

```bash
python -m venv .venv
.venv/Scripts/pip install pyautogui pyperclip Pillow psutil openpyxl watchdog requests send2trash
```

所有命令均使用 `.venv/Scripts/python` 执行。

## 可用脚本

五个脚本位于仓库根目录：`desktop_automation.py`（统一入口与基础工具）、`mouse_controller.py`（鼠标控制）、`keyboard_input.py`（键盘输入）、`ui_detect.py`（界面状态识别）；`detached_launcher.py` 负责独立进程启动与检查。

### 鼠标控制

```bash
.venv/Scripts/python mouse_controller.py position
.venv/Scripts/python mouse_controller.py size
.venv/Scripts/python mouse_controller.py move 100 200 [--dry-run]
.venv/Scripts/python mouse_controller.py click [x] [y] [--dry-run]
.venv/Scripts/python mouse_controller.py doubleclick [x] [y] [--dry-run]
.venv/Scripts/python mouse_controller.py rightclick [x] [y] [--dry-run]
.venv/Scripts/python mouse_controller.py drag 100 200 300 400 [--dry-run]
.venv/Scripts/python mouse_controller.py scroll 5 [--dry-run]
```

也可经统一入口调用：`desktop_automation.py mouse <命令> [参数]`。

安全机制：鼠标移到屏幕左上角 (0,0) 触发 Failsafe 立即中止；`--dry-run` 只预览不执行；坐标按多显示器虚拟屏幕校验，越界拒绝；点击坐标须成对提供，只给一个时拒绝；移动后校验落点（误差 ≤2px 才算 landed）；滚轮限幅 -100 至 100。

执行真实鼠标操作前，先用 `position` 记录原位置，操作后用 `move` 还原，避免干扰用户桌面。涉及点击应用时，先用 Windows API 将目标窗口置前，再点击，防止误触其他窗口。

### 键盘文字输入

模块 `keyboard_input.py`。提供三种打字方式，可靠性按以下顺序递减：

```bash
.venv/Scripts/python keyboard_input.py list                       # 列出窗口标题
.venv/Scripts/python keyboard_input.py window <关键字>             # 窗口可见性与矩形
.venv/Scripts/python keyboard_input.py api <窗口关键字> <文本>      # API 直接写入（推荐）
.venv/Scripts/python keyboard_input.py write <窗口关键字> <文本> [--focus X Y]  # 自动降级
.venv/Scripts/python keyboard_input.py read <窗口关键字>           # 读取控件文本（只读验证）
.venv/Scripts/python keyboard_input.py paste <文本>               # 剪贴板粘贴
.venv/Scripts/python keyboard_input.py keys <文本>                # 模拟按键
```

关键实测结论（必须遵守）：
- **默认规则：所有文字输入优先使用 API 直接写入（`api`），无需考虑窗口焦点。** 这是用户明确指定的长期规则。
- **API 直接写入（`api`）**：通过 Windows `WM_SETTEXT` 直接写控件文本，不依赖窗口焦点，支持中文，稳定可靠。注意它会**整体替换**控件原有文本，而非追加。
- **模拟按键（`keys`）在当前环境不可靠**：焦点竞争激烈时键盘事件会发给错误窗口（如 WorkBuddy 自身），实测写入目标记事本后文本为空。仅在必须触发按键事件（快捷键、游戏输入、不支持 WM_SETTEXT 的控件）时才使用，并先确认目标焦点。
- **Chromium / 浏览器地址栏例外**：Chrome、Edge 等浏览器的地址栏是 Chromium 自绘控件，不是标准 Win32 Edit，`api` 写入会返回"未找到 Edit 控件"。此时改用剪贴板粘贴流程：`SetForegroundWindow` → 鼠标点击地址栏 → `Ctrl+A` → 剪贴板写 URL → `Ctrl+V` → `Enter`。已实测此流程可完成真实网页导航。
- **微信 / Qt 自绘窗口例外（2026-12-03 实测）**：微信 4.x 主窗口类为 `Qt51514QWindowIcon`，枚举子控件仅得到 1 个 `MMUIRenderSubWindowHW`，**没有标准 Edit 控件**，`api` 必然返回"未找到 Edit 控件"（返回值含 `fallback: clipboard`）。正确做法是 `write <窗口> <文本> --focus X Y`：先点击输入框取得焦点，再自动降级为剪贴板粘贴。不要再对同一窗口反复尝试 API。
- **登录优先用 Google**：遇到任何提供 "Continue with Google" 的登录页，一律先用鼠标点击该按钮走 Google 账号登录，不手动输入用户名密码。已实测此流程可完成 GitHub 登录（Google 账号已登录 Chrome 时，选择账号即可）。GitHub 登录可能触发设备验证（GitHub Mobile 或邮箱验证码），此步骤需用户本人完成，不可代劳。
- **Windows 文件对话框多文件路径**：用 `api` 向"打开"对话框的文件名框写入多个路径时，必须用**单反斜杠**（`D:\\dir\\file`）。若经 bash 构造路径，双反斜杠（`D:\\\\dir`）会被 Windows 判为"文件名无效"。稳妥做法：用 Python `pathlib` 生成路径字符串后直接传给 `api_write`，不经过 shell 转义。路径间用空格分隔，每个路径用双引号包裹。已实测此方式一次选中 11 个文件上传成功。
- **剪贴板粘贴（`paste`）**支持中文，但依赖目标窗口焦点，仅作为 API 不可用时的备选。
- 验证写入结果用 `read`（`WM_GETTEXT`），比截图更可靠——截图时焦点可能被 WorkBuddy 抢走，导致画面不是目标窗口。

API 写入流程：枚举窗口找标题匹配 → 查找 Edit 子窗口 → `SendMessageW(WM_SETTEXT)` → 用 `WM_GETTEXT` 读回确认。

### 界面识别规范（必须遵守）

2026-12-03 两次微信端到端实测暴露 7 类"错误识别"问题（E1–E7）。以下规则用于消除误点、误判与误发，凡涉及 GUI 状态判断一律适用：

1. **禁止把截图视觉估算坐标直接用于点击**。放大截图经显示缩放后，视觉模型报告的坐标与原始像素存在偏差，实测两次误点相邻会话（「公众号」「服务号」）。所有点击坐标必须来自程序化数据：`ui_detect.py` 的窗口矩形、颜色区域段、网格中心。
2. **窗口存在 ≠ 窗口可见**。最小化到托盘时 `IsWindowVisible=False`，先 `ui_detect.py window <关键字>` 确认可见性与矩形，再用 `activate()` 恢复并置前。宿主（如 WorkBuddy）会反复抢前台，**每次点击前都要重新置前并校验 `active=True`**。
3. **单次截图无变化 ≠ 点击失败**。Qt 渲染可滞后数秒，实测点击会话项后 `diff_bbox=None` 但稍后画面正常。用 `wait_for_change()` 多次采样；即使超时也不得据此判定点击失败。
4. **列表会实时重排，禁止固定行号**。会话列表按最新消息排序，实测 14:07–14:09 连续重排。用 `highlight_row()` 检测当前高亮行中心与行高（微信实测中心 212、行高 65 px），按 ±行高 推算相邻行，点击后必须二次确认会话标题。
5. **临时弹出层必须单进程原子操作**。表情面板等弹出层失焦即关闭，跨命令调用会让后续点击落到列表并误切换会话。用 `atomic_flow()` 把「打开 → 选取 → 校验 → 提交」合并进同一个 Python 进程。
6. **文字输入自动降级**。`api` 返回「未找到 Edit 控件」即为自绘控件，用 `write <窗口> <文本> --focus X Y` 自动转剪贴板，不再重试 API。
7. **发送前必须校验**。`verify_region()` 确认输入框确有内容（实测表情插入后黄色像素 147 > 阈值 15）才允许点击发送；校验不通过一律中止，避免误发空/错内容。

命令示例（`box` 均为屏幕绝对像素 `x0,y0,x1,y1`）：

```bash
.venv/Scripts/python ui_detect.py window 微信
.venv/Scripts/python ui_detect.py highlight shot.png 630,34,870,680
.venv/Scripts/python ui_detect.py grid shot.png 660,110,1130,430 --color yellow
.venv/Scripts/python ui_detect.py check shot.png 878,524,1438,634 --color yellow --threshold 15
.venv/Scripts/python ui_detect.py wait 558,34,1454,682 --timeout 6
```

颜色阈值（`WECHAT_GREEN` / `EMOJI_YELLOW`）针对浅色主题、微信 4.x 标定；深色主题或其他应用需重新标定。

### 基础工具

```bash
.venv/Scripts/python desktop_automation.py scan <目录> [--ext .txt .log] [--limit 500]
.venv/Scripts/python desktop_automation.py screenshot <输出路径> [--region x,y,w,h] [--monitor 0]
.venv/Scripts/python desktop_automation.py clip-get
.venv/Scripts/python desktop_automation.py clip-set "文本"
.venv/Scripts/python desktop_automation.py sysinfo
.venv/Scripts/python desktop_automation.py trash <文件...> --yes [--allow-protected] [--dry-run]
```

`scan` 为只读、非递归（仅顶层文件），输出路径、大小、修改时间；stat 失败的文件记入 `skipped`。`trash` 需 `--yes` 显式确认，拒绝删除目录与符号链接，单批不超过 10 项，文件进入回收站而非永久删除；受保护目录下的文件须 `--allow-protected`；`--dry-run` 只预览不删除。

## GUI 程序意外退出的处理

**必须遵守**：用普通命令启动记事本等 GUI 程序，命令结束时程序会被执行环境一并回收。已验证 `DETACHED_PROCESS` 标志与 explorer 中转均无效；当前进程不在 Job Object 中。

解决方案是用工具的后台任务方式托管启动进程，可跨命令持续存活：

```bash
# 用 run_in_background=true 启动，保持进程存活
.venv/Scripts/python -c "import subprocess; p=subprocess.Popen(['notepad.exe']); p.wait()"

# 跨命令只读检查存活状态
.venv/Scripts/python detached_launcher.py check notepad.exe
.venv/Scripts/python detached_launcher.py check --pid 1234
```

## 安全边界

- 个人目录（桌面、下载、文档、主目录）的扫描只读，不执行移动/重命名/删除。
- 删除操作优先进回收站，需显式确认，小批量（≤10），绝不递归删除个人目录或系统目录。
- 任何部署、上线、发布操作，执行前必须先获得用户明确同意。
- 高风险操作前先用加粗文字警告并列出受影响文件，取得确认后执行。
- 任何向外部应用"提交/发送"的动作，执行前必须有可验证的前置条件（会话标题正确、输入框内容校验通过）。

## 验证记录

2026-12-03 实测通过：坐标查询、真实移动与还原、点击、dry-run、边界校验、统一入口转发；闭环验证——启动记事本 → 鼠标点击编辑区 → 键盘输入 → 截图确认文字出现；GUI 进程跨命令存活方案已验证；键盘输入三方式对比——模拟按键失败（文本为空）、剪贴板粘贴成功、API 直接写入成功，API 写入后读回一致；网页操作闭环——启动 Chrome → 鼠标点击地址栏 → 剪贴板粘贴 URL → 回车导航到 example.com → 鼠标点击页面链接跳转到 IANA Example Domains，两次跳转均通过窗口标题与截图确认。

2026-12-03 微信 4.x 端到端实测（两次，均成功）：
- **测试一**：恢复托盘中隐藏的微信窗口 → 切换 `Msdaier` 会话 → `api` 返回「未找到 Edit 控件」→ 剪贴板粘贴「晚上吃什么」→ 发送成功（14:02）。确认 Qt 窗口仅有 `MMUIRenderSubWindowHW` 子窗口，无标准 Edit。
- **测试二**：切换「男人们 (5)」群聊 → 打开表情面板 → 黄色像素检测出 10 列 × 5 行网格（间距 44 px）→ 点选第一行第一列「微笑」→ 输入框校验（147 黄色像素）→ 发送成功（14:12）。期间修正会话列表重排误点、弹出层跨调用失焦关闭两类问题。
- **成功判定标准**：聊天区新增消息 + 会话列表最后消息预览同步更新 + 输入框清空且无红色失败提示。
