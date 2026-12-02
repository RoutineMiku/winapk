"""Hyper-V 后端：通过 PowerShell Hyper-V 模块管理虚拟机。

Hyper-V 是 Windows 自带的裸机虚拟化，性能最好、快照完善，但对客户机设备
模拟很保守：没有 3D 加速、没有 USB 直通、音频只能走 RDP。
所有管理命令都需要管理员权限，因此诊断会明确提示以管理员身份运行。
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
from pathlib import Path

from ..store import data_dir
from .base import Backend, Capability, Cmd, Diagnosis, LaunchPlan

PS = "powershell.exe"


def find_powershell() -> str:
    found = shutil.which(PS)
    if found:
        return found
    for p in (
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe",
        Path(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"),
    ):
        if p.exists():
            return str(p)
    return PS


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _run_ps(script: str, timeout: int = 25) -> tuple[int, str]:
    try:
        r = subprocess.run(
            [find_powershell(), "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, timeout=timeout, errors="replace",
        )
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def _q(value: str) -> str:
    """PowerShell 单引号字面量转义。"""
    return "'" + str(value).replace("'", "''") + "'"


def _safe_name(name: str, vm_id: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]", "_", name, flags=re.UNICODE) or "VM"
    return f"winapk_{stem[:24]}_{vm_id[:6]}"


def ps_cmd(script: str, description: str, optional: bool = False,
           timeout: int = 60) -> Cmd:
    return Cmd(
        [find_powershell(), "-NoProfile", "-NonInteractive",
         "-ExecutionPolicy", "Bypass", "-Command", script],
        description, optional=optional, timeout=timeout,
    )


class HyperVBackend(Backend):
    id = "hyperv"
    label = "Hyper-V"
    description = "Windows 自带裸机虚拟化，性能最好但设备模拟保守"

    def __init__(self) -> None:
        self.admin = is_admin()
        self.module_ok = False
        rc, out = _run_ps(
            "if (Get-Command Get-VM -ErrorAction SilentlyContinue) { 'OK' } else { 'NO' }"
        )
        self.module_ok = "OK" in out

    def diagnose(self) -> Diagnosis:
        if not self.module_ok:
            return Diagnosis(
                engine=self.id,
                summary="未启用 Hyper-V 管理模块",
                hint="以管理员身份运行 tools/enable-hyperv.cmd，完成后重启电脑。"
                     "也可在「启用或关闭 Windows 功能」中勾选「Hyper-V」。",
                errors=["Get-VM 命令不可用"],
            )
        if not self.admin:
            return Diagnosis(
                engine=self.id, installed=True,
                summary="Hyper-V 已安装，但当前进程不是管理员",
                hint="右键 WinApk.exe →「以管理员身份运行」，"
                     "然后重新选择 Hyper-V 引擎。",
            )
        return Diagnosis(
            engine=self.id, installed=True, usable=True,
            summary="Hyper-V 可用（管理员权限）",
        )

    def capabilities(self) -> dict[str, Capability]:
        return {
            "x86_64": Capability(True, "Gen 2 虚拟机支持 Android-x86"),
            "aarch64": Capability(False, "需专用 ARM64 镜像与宿主机支持"),
            "gpu_3d": Capability(False, "仅基础 VGA，无 3D 加速"),
            "usb": Capability(False, "Hyper-V 不支持 USB 直通"),
            "bluetooth": Capability(False, "无 USB 直通，无法映射蓝牙适配器"),
            "audio": Capability(False, "仅可通过 RDP 音频重定向"),
            "snapshot": Capability(True, "检查点（Checkpoint）"),
            "network": Capability(True, "虚拟交换机 + NAT 端口映射"),
            "performance": Capability(True, "裸机虚拟化，接近原生"),
        }

    def build_plan(self, profile) -> LaunchPlan:  # noqa: C901
        vm_name = _safe_name(profile.name, profile.id)
        folder = data_dir() / "hyperv-vms"
        folder.mkdir(parents=True, exist_ok=True)
        vhd = folder / f"{profile.id}_system.vhdx"

        steps: list[Cmd] = []
        notes: list[str] = []
        if not self.module_ok:
            notes.append("未启用 Hyper-V 管理模块，以下命令仅为预览；"
                         "请管理员运行 tools/enable-hyperv.cmd 并重启。")

        # ---- 系统镜像：ISO 直接挂 DVD；raw 镜像转换成 VHDX ----
        image = str(profile.system_image or "")
        disk_arg = ""
        if image.lower().endswith(".iso"):
            notes.append("ISO 将作为 DVD 挂载，请在虚拟机内完成安装。")
        elif image:
            if not vhd.exists():
                # qemu-img 的 vpc 格式就是 Hyper-V 可读取的 VHD
                from ..qemu import BUNDLED_QEMU_DIR, _find_binary  # 局部导入避免循环
                qemu_img = _find_binary("qemu-img", BUNDLED_QEMU_DIR)
                if qemu_img is not None:
                    steps.append(Cmd(
                        [str(qemu_img), "convert", "-f", "raw", "-O", "vpc",
                         image, str(vhd.with_suffix(".vhd"))],
                        "raw 镜像转换为 Hyper-V VHD", timeout=600,
                    ))
                    disk_arg = str(vhd.with_suffix(".vhd"))
                else:
                    steps.append(ps_cmd(
                        f"Convert-VHD -Path {_q(image)} "
                        f"-DestinationPath {_q(str(vhd))} -VHDType Dynamic",
                        "镜像转换为 VHDX（需要可识别的 VHD 源）", timeout=600,
                    ))
                    disk_arg = str(vhd)
                    notes.append(
                        "未找到 qemu-img，Convert-VHD 只能处理 VHD/VHDX 源；"
                        "若是 raw .img，请先转换为 VHD 或使用镜像市场里的 ISO。"
                    )
            else:
                disk_arg = str(vhd)

        # ---- 虚拟交换机 ----
        steps.append(ps_cmd(
            "$sw = Get-VMSwitch -Name 'Default Switch' -ErrorAction SilentlyContinue; "
            "if ($null -eq $sw) { "
            "  $sw = Get-VMSwitch -SwitchType Internal -ErrorAction SilentlyContinue | Select-Object -First 1 "
            "}; "
            "if ($null -eq $sw) { "
            "  New-VMSwitch -Name 'winapk-nat' -SwitchType Internal | Out-Null; "
            "  $sw = Get-VMSwitch -Name 'winapk-nat' "
            "}; "
            "Write-Output $sw.Name",
            "选择或创建虚拟交换机", timeout=90,
        ))

        # ---- 创建 VM ----
        create = (
            f"$sw = Get-VMSwitch | Select-Object -First 1; "
            f"if (Get-VM -Name {_q(vm_name)} -ErrorAction SilentlyContinue) {{ "
            f"  Write-Output 'EXISTS' "
            f"}} else {{ "
            f"  New-VM -Name {_q(vm_name)} -Generation 2 "
            f"    -MemoryStartupBytes {max(512, int(profile.ram_mb))}MB "
            f"    -Path {_q(str(folder))} -SwitchName $sw.Name | Out-Null; "
            f"  Write-Output 'CREATED' "
            f"}}"
        )
        steps.append(ps_cmd(create, "创建 Hyper-V 虚拟机", timeout=120))

        steps.append(ps_cmd(
            f"Set-VMProcessor -VMName {_q(vm_name)} "
            f"-Count {max(1, int(profile.cpu_cores))}",
            "配置 CPU 核心数",
        ))
        steps.append(ps_cmd(
            f"Set-VMMemory -VMName {_q(vm_name)} -DynamicMemoryEnabled $false",
            "关闭动态内存",
        ))
        steps.append(ps_cmd(
            f"Set-VM -Name {_q(vm_name)} -CheckpointType Standard",
            "启用标准检查点", optional=True,
        ))

        if disk_arg:
            steps.append(ps_cmd(
                f"Add-VMHardDiskDrive -VMName {_q(vm_name)} -Path {_q(disk_arg)}",
                "挂载系统 VHD", optional=True,
            ))
        if image.lower().endswith(".iso"):
            steps.append(ps_cmd(
                f"Set-VMDvdDrive -VMName {_q(vm_name)} -Path {_q(image)}",
                "挂载 ISO 光盘",
            ))

        # ---- 网络与 ADB 端口转发 ----
        if profile.net_mode == "user" and profile.adb_host_port:
            steps.append(ps_cmd(
                f"netsh interface portproxy delete v4tov4 "
                f"listenport={profile.adb_host_port} listenaddress=0.0.0.0",
                "清理旧 ADB 端口映射", optional=True,
            ))
            steps.append(ps_cmd(
                f"$vm = Get-VM -Name {_q(vm_name)}; "
                f"$ip = ($vm.NetworkAdapters | Where-Object {{ $_.IPAddresses }} | "
                f"Select-Object -First 1 -ExpandProperty IPAddresses | "
                f"Where-Object {{ $_ -like '192.168.*' -or $_ -like '172.*' }} | "
                f"Select-Object -First 1); "
                f"if ($ip) {{ netsh interface portproxy add v4tov4 "
                f"listenport={profile.adb_host_port} connectport=5555 "
                f"connectaddress=$ip listenaddress=0.0.0.0; "
                f"Write-Output ('ADB -> ' + $ip + ':5555') }} else {{ "
                f"Write-Output '客户机尚无 IP，请在系统启动后手动配置 portproxy' }}",
                "配置 ADB 端口转发（若客户机已有 IP）", optional=True, timeout=90,
            ))
            notes.append(
                "Hyper-V 的 ADB 转发依赖客户机已获取 IP；若提示尚无 IP，"
                "请在系统启动后执行一次 portproxy 命令。"
            )
        else:
            steps.append(ps_cmd(
                f"Disconnect-VMNetworkAdapter -VMName {_q(vm_name)}",
                "断开网络", optional=True,
            ))

        if profile.snapshot:
            steps.append(ps_cmd(
                f"Checkpoint-VM -Name {_q(vm_name)} -SnapshotName winapk-temp",
                "创建检查点", optional=True,
            ))

        steps.append(ps_cmd(
            f"Start-VM -Name {_q(vm_name)}",
            "启动虚拟机", timeout=60,
        ))
        notes.append(
            "Hyper-V 虚拟机请用「虚拟机连接」窗口查看画面；"
            "本引擎不提供 3D 加速与 USB 直通。"
        )

        return LaunchPlan(
            engine=self.id,
            steps=steps,
            notes=notes,
            stop=ps_cmd(
                f"Stop-VM -Name {_q(vm_name)} -TurnOff -Force",
                "强制关闭虚拟机", optional=True, timeout=60,
            ),
            poll=ps_cmd(
                f"$v = Get-VM -Name {_q(vm_name)} -ErrorAction SilentlyContinue; "
                f"if ($v -and $v.State -eq 'Running') {{ Write-Output 'RUNNING' }}",
                "检查运行状态", timeout=20,
            ),
            display=vm_name,
            frontend="external",
        )
