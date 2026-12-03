# desktop-automation skill

安全优先的 Windows 桌面自动化技能包，为 WorkBuddy 提供鼠标控制、键盘输入、界面状态识别、文件扫描、截图与进程管理能力。

## 功能

- **鼠标**：移动、点击、双击、右键、拖拽、滚轮，含 Failsafe 急停与 `--dry-run` 预览
- **键盘**：API 直接写入（`WM_SETTEXT`，不依赖焦点）、剪贴板粘贴、模拟按键；自绘控件（Qt / Chromium / 微信）自动降级为剪贴板
- **界面识别**：窗口可见性与矩形探测、前台校验、颜色区域与高亮行检测、规则网格中心检测、发送前内容校验、渲染等待重试、弹出层单进程原子流程
- **工具**：窗口枚举、控件文本读取、只读目录扫描、截图、剪贴板、系统信息、回收站安全删除
- **进程**：解决 GUI 程序随命令行工具退出的问题，提供存活检查

## 安装

### Windows（PowerShell）

```powershell
./install.ps1
```

### 手动安装

1. 复制本目录到 `~/.workbuddy/skills/desktop-automation/`
2. 安装依赖：`pip install -r requirements.txt`
3. 重启 WorkBuddy 或在会话中加载技能

> 注意：仓库中 `.py` 脚本平铺在根目录，`install.ps1` 会把它们归入安装后的 `scripts/` 目录。若手动复制，请自行建立 `scripts/` 并移入 5 个 `.py`，以与 `SKILL.md` 中的命令路径一致。

安装后，说"你来操作"即可触发技能，无需重复说明。

## 快速使用

技能激活后，WorkBuddy 会自动调用以下脚本：

```powershell
# 鼠标
.venv/Scripts/python scripts/mouse_controller.py move 100 200
.venv/Scripts/python scripts/mouse_controller.py click 100 200

# 界面识别（禁止用截图视觉估算坐标直接点击）
.venv/Scripts/python scripts/ui_detect.py window 微信
.venv/Scripts/python scripts/ui_detect.py highlight shot.png 630,34,870,680
.venv/Scripts/python scripts/ui_detect.py grid shot.png 660,110,1130,430 yellow
.venv/Scripts/python scripts/ui_detect.py check shot.png 878,524,1438,634 yellow 15

# 打字（默认优先 API 直写；自绘控件自动降级）
.venv/Scripts/python scripts/keyboard_input.py api "记事本" "要输入的文字"
.venv/Scripts/python scripts/keyboard_input.py write "微信" "晚上吃什么" --focus 1100 580
.venv/Scripts/python scripts/keyboard_input.py read "记事本"

# 只读扫描、截图、系统信息
.venv/Scripts/python scripts/desktop_automation.py scan <目录>
.venv/Scripts/python scripts/desktop_automation.py screenshot <路径>
.venv/Scripts/python scripts/desktop_automation.py sysinfo
```

## 安全约定

- 打字默认用 API 直写，不依赖窗口焦点；自绘控件自动降级到剪贴板
- 界面坐标一律来自程序化像素 / Win32 数据，不用截图视觉估算
- 任何"发送 / 提交"动作前必须校验会话标题与输入框内容，未通过则中止
- 个人目录（桌面/下载/文档）扫描只读，不执行移动/删除
- 删除操作进回收站，需 `--yes` 确认，单批 ≤10
- 部署/发布前必须用户确认

## 测试报告

见 [TEST_REPORT.md](TEST_REPORT.md)：2026-12-03 微信 4.x 两次端到端实测、7 类错误识别问题分析与对应代码修正。

## 换电脑迁移

复制整个目录到新电脑，运行 `install.ps1` 即可。或在 GitHub 仓库克隆后安装。

## 许可

MIT
