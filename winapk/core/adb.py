"""ADB 客户端封装：定位/下载 platform-tools、连接设备、安装 APK。

安卓虚拟机通过用户态网络的 5555 端口暴露 ADB，宿主机用 adb connect 即可安装应用。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import zipfile
from pathlib import Path

from .store import data_dir

PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"


def adb_dir() -> Path:
    return data_dir() / "platform-tools"


def find_adb() -> Path | None:
    """按 内置目录 → PATH → 常见 SDK 路径 的顺序查找 adb。"""
    bundled = adb_dir() / ("adb.exe" if os.name == "nt" else "adb")
    if bundled.exists():
        return bundled
    found = shutil.which("adb")
    if found:
        return Path(found)
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    for c in (
        local / "Android" / "Sdk" / "platform-tools" / "adb.exe",
        Path(os.environ.get("USERPROFILE", "")) / "AppData" / "Local" / "Android" / "Sdk" / "platform-tools" / "adb.exe",
    ):
        if c.exists():
            return c
    return None


def download_platform_tools(dest_zip: Path) -> Path:
    """下载并解压官方 platform-tools（约 12 MB）。"""
    import urllib.request

    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        PLATFORM_TOOLS_URL, headers={"User-Agent": "Mozilla/5.0 winapk"}
    )
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest_zip, "wb") as f:
        while True:
            buf = resp.read(1 << 20)
            if not buf:
                break
            f.write(buf)
    with zipfile.ZipFile(dest_zip) as zf:
        zf.extractall(dest_zip.parent)
    return adb_dir() / "adb.exe"


def run(args: list[str], timeout: int = 30) -> tuple[int, str]:
    """执行 adb 命令，返回 (返回码, 合并输出)。"""
    adb = find_adb()
    if adb is None:
        return 127, "未找到 adb，请先在“设备”面板中下载 platform-tools"
    try:
        p = subprocess.run(
            [str(adb), *args], capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "adb 命令超时"
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def connect(host: str = "127.0.0.1", port: int = 5555) -> tuple[bool, str]:
    code, out = run(["connect", f"{host}:{port}"], timeout=15)
    ok = "connected" in out.lower() and "cannot" not in out.lower()
    return ok, out.strip()


def devices() -> list[tuple[str, str]]:
    code, out = run(["devices"])
    result = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            result.append((parts[0], parts[1]))
    return result


def install_apk(serial: str, apk: str) -> tuple[bool, str]:
    """安装 APK，返回 (是否成功, 输出)。自动处理常见失败（-r 覆盖安装）。"""
    if not Path(apk).exists():
        return False, "APK 文件不存在"
    code, out = run(["-s", serial, "install", "-r", "-g", apk], timeout=300)
    return code == 0 and "Success" in out, out.strip()


def shell(serial: str, cmd: str, timeout: int = 30) -> tuple[int, str]:
    return run(["-s", serial, "shell", cmd], timeout=timeout)


def start_app(serial: str, package: str) -> tuple[int, str]:
    return shell(serial, f"monkey -p {package} -c android.intent.category.LAUNCHER 1")


def enable_adb_over_network(serial: str) -> tuple[int, str]:
    """在客户机内开启 tcpip 5555（部分系统默认已开）。"""
    return shell(serial, "setprop service.adb.tcp.port 5555; stop adbd; start adbd")
