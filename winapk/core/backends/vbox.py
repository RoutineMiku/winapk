"""VirtualBox 后端：通过 VBoxManage CLI 创建并运行虚拟机。

优点：成熟稳定、USB 透传完善、快照和显卡 3D 支持较好。
缺点：需要单独安装 VirtualBox，Android-x86 在 VBox 下的 3D 加速仍属实验性。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from ..store import data_dir
from .base import Backend, Capability, Cmd, Diagnosis, LaunchPlan

VBOX_DOWNLOAD = "https://www.virtualbox.org/wiki/Downloads"


def find_vboxmanage() -> Path | None:
    """定位 VBoxManage.exe。"""
    found = shutil.which("VBoxManage")
    if found:
        return Path(found)
    for base in (
        os.environ.get("VBOX_INSTALL_PATH", ""),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ):
        if not base:
            continue
        for rel in ("Oracle/VirtualBox/VBoxManage.exe", "VirtualBox/VBoxManage.exe"):
            p = Path(base) / rel
            if p.exists():
                return p
    return None


def _run(argv: list[str], timeout: int = 20) -> tuple[int, str]:
    try:
        r = subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, errors="replace"
        )
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def _safe_name(name: str, vm_id: str) -> str:
    """VirtualBox 虚拟机名：只用 ASCII，附 id 后缀避免重名。"""
    stem = re.sub(r"[^A-Za-z0-9_-]", "_", name, flags=re.UNICODE) or "VM"
    stem = stem[:24]
    return f"winapk_{stem}_{vm_id[:6]}"


class VirtualBoxBackend(Backend):
    id = "vbox"
    label = "VirtualBox"
    description = "成熟的桌面虚拟化软件，USB 透传与快照完善"

    def __init__(self, exe: Path | None = None) -> None:
        self.exe = exe if exe is not None else find_vboxmanage()
        self.version = ""
        if self.exe is not None:
            rc, out = _run([str(self.exe), "--version"], 15)
            if rc == 0 and out.strip():
                self.version = out.strip().splitlines()[0]

    def diagnose(self) -> Diagnosis:
        if self.exe is None:
            return Diagnosis(
                engine=self.id,
                summary="未安装 VirtualBox",
                hint=f"从 {VBOX_DOWNLOAD} 下载安装后重启 WinApk；"
                     "安装时请确保勾选「USB 支持」。",
            )
        if not self.version:
            return Diagnosis(
                engine=self.id, installed=True,
                summary="找到 VBoxManage.exe，但无法获取版本",
                hint="检查 VirtualBox 安装是否完整，或把 VBOX_INSTALL_PATH 指向安装目录。",
            )
        rc, out = _run([str(self.exe), "list", "vms"], 20)
        if rc != 0:
            return Diagnosis(
                engine=self.id, installed=True,
                summary=f"VirtualBox {self.version} 已安装，但命令执行失败",
                hint="可能是权限或安装损坏：" + out[:120],
                errors=[out[:200]],
            )
        return Diagnosis(
            engine=self.id, installed=True, usable=True,
            summary=f"VirtualBox {self.version} 可用",
            hint="",
        )

    def capabilities(self) -> dict[str, Capability]:
        return {
            "x86_64": Capability(True, "支持 Android-x86 / Bliss OS"),
            "aarch64": Capability(True, "实验性，需启用 Hyper-V 与 EFI 支持"),
            "gpu_3d": Capability(True, "VMSVGA 3D 加速（实验性）"),
            "usb": Capability(True, "支持 USB 过滤规则，含蓝牙适配器"),
            "bluetooth": Capability(True, "通过 USB 蓝牙适配器透传"),
            "audio": Capability(True, "HDA 声卡"),
            "snapshot": Capability(True, "内置快照"),
            "network": Capability(True, "NAT + ADB 端口转发"),
            "performance": Capability(True, "硬件虚拟化（VT-x/AMD-V）"),
        }

    def build_plan(self, profile) -> LaunchPlan:  # noqa: C901
        exe = str(self.exe or "VBoxManage.exe")
        vm_name = _safe_name(profile.name, profile.id)
        folder = data_dir() / "vbox-vms"
        folder.mkdir(parents=True, exist_ok=True)

        steps: list[Cmd] = [
            Cmd(
                [exe, "createvm", "--name", vm_name, "--register",
                 "--basefolder", str(folder)],
                "创建并注册虚拟机",
                optional=True,     # 已存在时忽略
            ),
        ]

        # ---- CPU / 内存 / 显卡 / 声卡 ----
        gpu_3d = profile.gpu_mode in ("auto", "virtio-gl")
        mod = [
            exe, "modifyvm", vm_name,
            "--memory", str(max(512, int(profile.ram_mb))),
            "--cpus", str(max(1, int(profile.cpu_cores))),
            "--graphicscontroller", "vmsvga" if gpu_3d else "vboxvga",
            "--accelerate3d", "on" if gpu_3d else "off",
            "--boot1", "dvd" if str(profile.system_image).lower().endswith(".iso") else "disk",
            "--boot2", "disk",
            "--vrde", "off",
        ]
        if profile.audio:
            mod += ["--audiocontroller", "hda"]
            steps.append(Cmd([exe, "modifyvm", vm_name, "--audio", "dsound"],
                             "启用 DirectSound 音频", optional=True))
        else:
            mod += ["--audio", "none"]
        steps.append(Cmd(mod, "配置 CPU / 内存 / 显卡 / 声卡"))

        # ---- 网络：NAT + ADB 端口转发 ----
        if profile.net_mode == "user":
            steps.append(Cmd(
                [exe, "modifyvm", vm_name, "--nic1", "nat"],
                "配置 NAT 网络",
            ))
            if profile.adb_host_port:
                steps.append(Cmd(
                    [exe, "modifyvm", vm_name, "--natpf1", "delete", "adb"],
                    "清理旧 ADB 转发规则", optional=True,
                ))
                steps.append(Cmd(
                    [exe, "modifyvm", vm_name, "--natpf1",
                     f"adb,tcp,,{profile.adb_host_port},,5555"],
                    f"转发宿主 {profile.adb_host_port} → 客户机 5555（ADB）",
                ))
        else:
            steps.append(Cmd([exe, "modifyvm", vm_name, "--nic1", "none"],
                             "禁用网络"))

        # ---- 存储控制器 ----
        steps.append(Cmd(
            [exe, "storagectl", vm_name, "--name", "SATA", "--add", "sata",
             "--controller", "IntelAhci"],
            "添加 SATA 控制器", optional=True,
        ))

        # ---- 系统镜像 ----
        image = str(profile.system_image or "")
        notes: list[str] = []
        if self.exe is None:
            notes.append("未检测到 VirtualBox，以下命令仅为预览；请先安装 VirtualBox。")
        if image.lower().endswith(".iso"):
            steps.append(Cmd(
                [exe, "storageattach", vm_name, "--storagectl", "SATA",
                 "--port", "1", "--device", "0", "--type", "dvddrive", "--medium", image],
                "挂载 ISO 光盘",
            ))
        elif image:
            converted = folder / f"{profile.id}_system.vdi"
            raw = Path(image)
            if raw.suffix.lower() in (".img", ".raw") and not converted.exists():
                steps.append(Cmd(
                    [exe, "convertfromraw", image, str(converted), "--format", "VDI"],
                    "把 raw 镜像转换为 VDI", timeout=300,
                ))
                notes.append("首次启动需要把 raw 镜像转换为 VDI，大镜像可能需要几分钟。")
                medium = str(converted)
            else:
                medium = image
            steps.append(Cmd(
                [exe, "storageattach", vm_name, "--storagectl", "SATA",
                 "--port", "0", "--device", "0", "--type", "hdd", "--medium", medium],
                "挂载系统磁盘",
            ))

        # ---- 数据盘 ----
        if profile.data_disk:
            dd = Path(profile.data_disk)
            if dd.suffix.lower() == ".vdi" and not dd.exists():
                steps.append(Cmd(
                    [exe, "createmedium", "disk", "--filename", str(dd),
                     "--size", str(max(1, int(profile.data_disk_gb)) * 1024),
                     "--format", "VDI"],
                    "创建 VDI 数据盘", timeout=300,
                ))
            steps.append(Cmd(
                [exe, "storageattach", vm_name, "--storagectl", "SATA",
                 "--port", "0", "--device", "1", "--type", "hdd", "--medium", str(dd)],
                "挂载数据盘", optional=True,
            ))

        # ---- USB 透传（蓝牙适配器等）----
        for i, dev in enumerate(profile.usb_passthrough):
            vid = str(dev.get("vendorid", "")).replace("0x", "")
            pid = str(dev.get("productid", "")).replace("0x", "")
            if not vid or not pid:
                continue
            steps.append(Cmd(
                [exe, "usbfilter", "add", str(i), "--target", vm_name,
                 "--name", f"usb_{i}", "--vendorid", vid, "--productid", pid],
                f"透传 USB {vid}:{pid}", optional=True,
            ))

        # ---- 快照 ----
        if profile.snapshot:
            steps.append(Cmd(
                [exe, "snapshot", vm_name, "take", "winapk-temp"],
                "创建临时快照", optional=True,
            ))

        steps.append(Cmd(
            [exe, "startvm", vm_name, "--type", "separate"],
            "启动虚拟机窗口", timeout=30,
        ))

        notes.append(
            "VirtualBox 窗口由 VBoxManage 拉起，关闭窗口即关机；"
            "「关机」按钮会执行 poweroff。"
        )
        return LaunchPlan(
            engine=self.id,
            steps=steps,
            notes=notes,
            stop=Cmd([exe, "controlvm", vm_name, "poweroff"],
                     "强制关闭虚拟机", optional=True),
            poll=Cmd([exe, "list", "runningvms"], "检查运行状态"),
            display=vm_name,
            frontend="external",
        )
