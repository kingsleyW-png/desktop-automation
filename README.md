# desktop-automation skill

安全优先的 Windows 桌面自动化技能包，为 WorkBuddy 提供鼠标控制、键盘输入、文件扫描、截图与进程管理能力。

## 功能

- **鼠标**：移动、点击、双击、右键、拖拽、滚轮，含 Failsafe 急停与 `--dry-run` 预览
- **键盘**：API 直接写入（`WM_SETTEXT`，不依赖焦点）、剪贴板粘贴、模拟按键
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

安装后，说"你来操作"即可触发技能，无需重复说明。

## 快速使用

技能激活后，WorkBuddy 会自动调用以下脚本：

```powershell
# 鼠标
.venv/Scripts/python scripts/mouse_controller.py move 100 200
.venv/Scripts/python scripts/mouse_controller.py click 100 200

# 打字（默认优先 API 直写）
.venv/Scripts/python scripts/keyboard_input.py api "记事本" "要输入的文字"
.venv/Scripts/python scripts/keyboard_input.py read "记事本"

# 只读扫描、截图、系统信息
.venv/Scripts/python scripts/desktop_automation.py scan <目录>
.venv/Scripts/python scripts/desktop_automation.py screenshot <路径>
.venv/Scripts/python scripts/desktop_automation.py sysinfo
```

## 安全约定

- 打字默认用 API 直写，不依赖窗口焦点
- 个人目录（桌面/下载/文档）扫描只读，不执行移动/删除
- 删除操作进回收站，需 `--yes` 确认，单批 ≤10
- 部署/发布前必须用户确认

## 换电脑迁移

复制整个目录到新电脑，运行 `install.ps1` 即可。或在 GitHub 仓库克隆后安装。

## 许可

MIT
