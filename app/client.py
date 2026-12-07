"""商标建议书工作台 · 桌面客户端。

双击启动：自己在后台起本地服务，再开一个独立窗口，不经过浏览器。
关掉窗口，后台服务一起退出。
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

import webview

if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent

PORT = 8765
URL = f"http://127.0.0.1:{PORT}"

BG = "#0E1A2B"
TITLE = "商标建议书工作台"


def port_open() -> bool:
    s = socket.socket()
    s.settimeout(0.6)
    try:
        return s.connect_ex(("127.0.0.1", PORT)) == 0
    finally:
        s.close()


def python_exe() -> Path:
    """打包成 exe 时用自带解释器，开发时用 .venv310。"""
    if getattr(sys, "frozen", False):
        cand = ROOT / ".venv310" / "Scripts" / "python.exe"
        return cand if cand.exists() else Path(sys.executable)
    return Path(sys.executable)


def start_server() -> subprocess.Popen | None:
    if port_open():
        return None
    flags = 0x08000000 if sys.platform == "win32" else 0        # CREATE_NO_WINDOW
    p = subprocess.Popen(
        [str(python_exe()), str(ROOT / "app" / "server.py")],
        cwd=str(ROOT), creationflags=flags,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        if port_open():
            return p
        time.sleep(0.5)
    return p


def main() -> None:
    srv = start_server()
    if not port_open():
        webview.create_window("启动失败", html=(
            "<body style='font-family:sans-serif;padding:40px'>"
            "<h3>本地服务没起来</h3><p>请检查 8765 端口是否被占用，"
            "或手动运行 .venv310\\Scripts\\python.exe app\\server.py 看报错。</p></body>"),
            width=520, height=260)
        webview.start()
        return

    icon = ROOT / "app" / "icon.png"
    webview.create_window(
        TITLE, URL,
        width=1360, height=880, min_size=(1100, 700),
        background_color=BG, text_select=True,
    )
    webview.start()
    if srv:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:                                       # noqa: BLE001
            srv.kill()


if __name__ == "__main__":
    main()
