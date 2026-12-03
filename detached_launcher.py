"""独立进程启动器 —— 解决 GUI 程序随命令行工具退出被回收的问题。

根因：命令行工具（Bash/PowerShell）退出时，会连带终止其派生的子进程，
导致记事本等 GUI 程序"打开后意外退出"。

方案：使用 Windows 进程创建标志 DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP，
让子进程脱离父进程的控制台生命周期，从而跨命令持续存活。

用法：
    python detached_launcher.py launch notepad.exe
    python detached_launcher.py launch "C:/Program Files (x86)/Tencent/微信web开发者工具/微信开发者工具.exe"
    python detached_launcher.py check notepad.exe
"""

from __future__ import annotations

import argparse
import subprocess
import sys

import psutil

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def launch(executable: str, args: list[str] | None = None) -> dict:
    """以脱离父进程生命周期的方式启动程序。"""
    cmd = [executable] + (args or [])
    kwargs = {
        "creationflags": DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
        "close_fds": True,
    }
    if sys.platform == "win32":
        kwargs["startupinfo"] = subprocess.STARTUPINFO()

    proc = subprocess.Popen(cmd, **kwargs)
    return {
        "action": "launch",
        "executable": executable,
        "args": args or [],
        "pid": proc.pid,
        "detached": True,
    }


def check(name: str) -> dict:
    """检查名称匹配的进程是否存活（只读）。"""
    found = [
        {"pid": p.info["pid"], "name": p.info["name"]}
        for p in psutil.process_iter(["pid", "name"])
        if p.info["name"] and name.lower() in p.info["name"].lower()
    ]
    return {"action": "check", "query": name, "count": len(found), "processes": found}


def main() -> None:
    import json

    parser = argparse.ArgumentParser(description="独立进程启动器")
    sub = parser.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="以脱离模式启动程序")
    p_launch.add_argument("executable")
    p_launch.add_argument("args", nargs="*")

    p_check = sub.add_parser("check", help="检查进程存活")
    p_check.add_argument("name")

    args = parser.parse_args()
    if args.command == "launch":
        print(json.dumps(launch(args.executable, args.args), ensure_ascii=False))
    elif args.command == "check":
        print(json.dumps(check(args.name), ensure_ascii=False))


if __name__ == "__main__":
    main()
