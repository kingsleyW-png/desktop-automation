"""独立进程启动器 —— 解决 GUI 程序随命令行工具退出被回收的问题。

根因：命令行工具（Bash/PowerShell）退出时，会连带终止其派生的子进程，
导致记事本等 GUI 程序“打开后意外退出”。

关于 DETACHED_PROCESS 的重要更正（2026-12-03 实测）：
DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP 标志经验证是无效的——
用普通命令启动的 GUI 程序仍会在命令结束时被执行环境一并回收，
explorer 中转同样无效。真正让进程跨命令存活的机制，是宿主工具的
后台任务方式（run_in_background=true）托管启动进程。本模块仍保留
这些创建标志（无害），但不再声称它们是存活机制；launch() 只负责
启动并在约 1 秒内轮询确认进程确实存活，check() 负责跨命令只读
检查存活状态。

用法：
    python detached_launcher.py launch notepad.exe
    python detached_launcher.py launch "C:/Program Files (x86)/Tencent/微信web开发者工具/微信开发者工具.exe"
    python detached_launcher.py check notepad.exe
    python detached_launcher.py check --pid 1234
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil

# 保留的创建标志：实测对跨命令存活无效（见模块 docstring），
# 仅作脱离控制台的尽力尝试，不可依赖。
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def _exe_exists(executable: str) -> bool:
    """可执行文件是否存在：含路径分隔符时按路径判断，否则查 PATH。"""
    if "/" in executable or "\\" in executable:
        return Path(executable).expanduser().exists()
    return shutil.which(executable) is not None


def _process_info(proc: psutil.Process) -> dict:
    """尽力读取进程信息；个别字段取不到时填 None，不抛异常。"""
    try:
        name = proc.name()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        name = None
    try:
        exe = proc.exe()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        exe = None
    try:
        create_time = proc.create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        create_time = None
    return {
        "pid": proc.pid,
        "name": name,
        "exe": exe,
        "create_time": create_time,
    }


def launch(executable: str, args: list[str] | None = None) -> dict:
    """启动程序并在约 1 秒内轮询确认其存活。

    可执行文件不存在、或启动抛 OSError 时返回 JSON 错误对象，
    不直接抛异常。返回 {"ok", "pid", "alive", ...}。
    """
    if not _exe_exists(executable):
        return {
            "ok": False,
            "action": "launch",
            "executable": executable,
            "error": f"找不到可执行文件：{executable}",
        }
    cmd = [executable] + (args or [])
    kwargs: dict = {}
    if sys.platform == "win32":
        # creationflags 只在 Windows 上有意义；其他平台不传。
        kwargs["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        kwargs["startupinfo"] = subprocess.STARTUPINFO()
        kwargs["close_fds"] = True
    try:
        proc = subprocess.Popen(cmd, **kwargs)
    except OSError as exc:
        return {
            "ok": False,
            "action": "launch",
            "executable": executable,
            "args": args or [],
            "error": f"启动失败：{exc}",
        }
    # 轮询约 1 秒确认进程确实存活（刚启动的进程可能立即退出）。
    alive = False
    deadline = time.time() + 1.0
    while time.time() < deadline:
        try:
            alive = psutil.Process(proc.pid).is_running()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            alive = False
        if alive:
            break
        time.sleep(0.1)
    return {
        "ok": alive,
        "action": "launch",
        "executable": executable,
        "args": args or [],
        "pid": proc.pid,
        "alive": alive,
        "detached": True,
    }


def check(name: str | None = None, pid: int | None = None) -> dict:
    """检查进程是否存活（只读）。

    --pid：按 pid 精确检查，返回 pid + create_time + exe 路径，
    供调用方比对确认是同一个进程（而非 pid 被复用的另一个进程）；
    若同时给了 name，还会校验名字是否匹配。
    按名字检查时仍为子串匹配，但每个匹配项都报告
    pid / name / exe / create_time。单个进程抛 AccessDenied /
    NoSuchProcess 时跳过该进程，不使整个检查崩溃。
    """
    if pid is not None:
        try:
            proc = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return {
                "ok": True, "action": "check", "pid": pid,
                "found": False, "process": None,
            }
        except psutil.AccessDenied as exc:
            return {
                "ok": False, "action": "check", "pid": pid,
                "found": False, "process": None,
                "error": f"无权访问进程 {pid}：{exc}",
            }
        info = _process_info(proc)
        if name and info["name"] and name.lower() not in info["name"].lower():
            return {
                "ok": True, "action": "check", "pid": pid,
                "found": False, "process": info,
                "name_mismatch": True,
            }
        return {
            "ok": True, "action": "check", "pid": pid,
            "found": True, "process": info,
        }

    if not name:
        return {
            "ok": False, "action": "check",
            "error": "check 需要 --pid 或进程名，二者至少给一个",
        }
    found = []
    for p in psutil.process_iter(["pid", "name", "exe", "create_time"]):
        try:
            info = p.info
            pname = info.get("name") if isinstance(info, dict) else None
            if pname and name.lower() in pname.lower():
                found.append(
                    {
                        "pid": info.get("pid"),
                        "name": pname,
                        "exe": info.get("exe"),
                        "create_time": info.get("create_time"),
                    }
                )
        except (psutil.AccessDenied, psutil.NoSuchProcess,
                psutil.ZombieProcess):
            # 单个进程无权访问 / 已退出：跳过，不中断整个检查。
            continue
    return {"ok": True, "action": "check", "query": name,
            "count": len(found), "processes": found}


def main() -> None:
    import json

    parser = argparse.ArgumentParser(description="独立进程启动器")
    sub = parser.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="以脱离模式启动程序")
    p_launch.add_argument("executable")
    p_launch.add_argument("args", nargs="*")

    p_check = sub.add_parser("check", help="检查进程存活")
    p_check.add_argument("name", nargs="?", default=None,
                         help="进程名（子串匹配）；与 --pid 二选一")
    p_check.add_argument("--pid", type=int, default=None,
                         help="按 pid 精确检查，返回 pid/create_time/exe")

    args = parser.parse_args()
    if args.command == "launch":
        print(json.dumps(launch(args.executable, args.args), ensure_ascii=False))
    elif args.command == "check":
        print(json.dumps(check(args.name, args.pid), ensure_ascii=False))


if __name__ == "__main__":
    main()
