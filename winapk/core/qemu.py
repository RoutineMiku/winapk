"""QEMU 后端封装：定位可执行文件、探测能力、构建启动命令行。

支持：
- 加速器自动回退（WHPX → TCG）
- 显卡三档：std VGA / virtio-gpu / virtio-vga-gl（virgl 3D 加速）
- 网络：用户态 NAT + ADB 端口转发
- USB 设备透传（含蓝牙适配器）
- 音频后端自动探测（不同 QEMU 构建差异很大）
- 快照模式、ISO/raw 镜像智能引导
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# 打包/用户内置 QEMU 的目录（把 qemu-system-*.exe、qemu-img.exe 放进来即可）
BUNDLED_QEMU_DIR = Path(os.environ.get("LOCALAPPDATA", "")) / "winapk" / "qemu"

# 常见 QEMU 安装位置（Windows）
_SEARCH_DIRS = [
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "qemu",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "qemu",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "qemu",
    BUNDLED_QEMU_DIR,
]

# 显卡模式（对用户展示的名称 → 内部标识）
GPU_MODES = {
    "auto": "自动（推荐：优先 3D 加速，失败回退）",
    "std": "VGA 标准（兼容性最好，软件渲染）",
    "virtio": "virtio-gpu（2D 加速）",
    "virtio-gl": "virtio-vga-gl（virgl 3D 加速，需 OpenGL）",
}


@dataclass
class QemuBackend:
    """描述一套可用的 QEMU 可执行文件集合及其能力。"""

    root: Path | None = None
    system_x86_64: Path | None = None
    system_aarch64: Path | None = None
    qemu_img: Path | None = None
    accelerators: list[str] = field(default_factory=list)
    audio_drivers: list[str] = field(default_factory=list)
    devices: list[str] = field(default_factory=list)
    edk2_aarch64: Path | None = None

    @property
    def available(self) -> bool:
        return self.system_x86_64 is not None or self.system_aarch64 is not None

    def system_binary(self, arch: str) -> Path | None:
        return self.system_x86_64 if arch == "x86_64" else self.system_aarch64

    # ---- 能力查询 ----
    @property
    def has_whpx(self) -> bool:
        return "whpx" in self.accelerators

    @property
    def has_virgl(self) -> bool:
        return "virtio-vga-gl" in self.devices

    @property
    def has_usb_host(self) -> bool:
        return "usb-host" in self.devices

    def best_audio_driver(self) -> str | None:
        """按 Windows 优先级挑选音频后端；全部不可用则返回 None。"""
        for drv in ("dsound", "sdl", "wav", "none"):
            if drv in self.audio_drivers:
                return None if drv == "none" else drv
        return None

    def summary(self) -> str:
        parts = []
        parts.append("WHPX 已启用" if self.has_whpx else "TCG 软件模拟")
        if self.has_virgl:
            parts.append("virgl 3D 可用")
        if self.has_usb_host:
            parts.append("USB 透传可用")
        drv = self.best_audio_driver()
        parts.append(f"音频 {drv}" if drv else "无音频")
        return " | ".join(parts)


def _find_binary(name: str, root: Path | None) -> Path | None:
    if root is not None:
        p = root / name
        if p.exists():
            return p
        p_exe = root / (name + ".exe")
        if p_exe.exists():
            return p_exe
    found = shutil.which(name)
    if found:
        return Path(found)
    for d in _SEARCH_DIRS:
        p = d / (name + ".exe")
        if p.exists():
            return p
    return None


def _probe(probe: Path, *args: str) -> str:
    try:
        return subprocess.run(
            [str(probe), *args], capture_output=True, text=True, timeout=15,
            errors="replace",
        ).stdout
    except Exception:
        return ""


def detect_backend(root: Path | None = None) -> QemuBackend:
    """探测本机 QEMU 环境：加速器、音频后端、关键设备、ARM64 UEFI 固件。"""
    backend = QemuBackend(root=root)
    backend.system_x86_64 = _find_binary("qemu-system-x86_64", root)
    backend.system_aarch64 = _find_binary("qemu-system-aarch64", root)
    backend.qemu_img = _find_binary("qemu-img", root)

    probe = backend.system_x86_64 or backend.system_aarch64
    if probe is not None:
        out = _probe(probe, "-accel", "help")
        backend.accelerators = [
            ln.strip() for ln in out.splitlines() if ln.strip() and not ln.startswith("Accelerators")
        ] or ["tcg"]

        out = _probe(probe, "-audiodev", "help")
        backend.audio_drivers = [
            ln.strip() for ln in out.splitlines()
            if ln.strip() and not ln.startswith("Available")
        ]

        out = _probe(probe, "-device", "help")
        backend.devices = [
            ln.split('"')[1] for ln in out.splitlines() if ln.startswith('name "')
        ]

        # 若 QEMU 安装目录可推断，取同目录下的 ARM64 UEFI 固件
        install_dir = probe.parent
        for c in (
            install_dir / "share" / "edk2-aarch64" / "QEMU_EFI.fd",
            install_dir / "edk2-aarch64" / "QEMU_EFI.fd",
        ):
            if c.exists():
                backend.edk2_aarch64 = c
                break
    return backend


@dataclass
class VMLaunchConfig:
    """一次 VM 启动的全部参数。"""

    name: str
    arch: str = "x86_64"          # x86_64 | aarch64
    cpu_cores: int = 4
    ram_mb: int = 4096
    system_image: str = ""        # 系统镜像（ISO / raw img）
    data_disk: str = ""           # 数据盘 qcow2
    adb_host_port: int = 5555
    gpu_mode: str = "auto"        # auto | std | virtio | virtio-gl
    net_mode: str = "user"        # user | none
    audio: bool = True
    usb_passthrough: list[dict] = field(default_factory=list)  # [{"vendorid","productid","name"}]
    snapshot: bool = False        # 临时快照模式，退出即还原
    extra_args: list[str] = field(default_factory=list)


def _pick_gpu(backend: QemuBackend, cfg: VMLaunchConfig) -> tuple[list[str], list[str], bool]:
    """返回 (设备参数, 显示参数, 是否启用 GL)。"""
    mode = cfg.gpu_mode
    if mode == "auto":
        mode = "virtio-gl" if backend.has_virgl else "std"

    if mode == "virtio-gl" and backend.has_virgl:
        if cfg.arch == "x86_64":
            return ["-device", "virtio-vga-gl"], ["-display", "sdl,gl=on"], True
        return ["-device", "virtio-gpu-gl-pci"], ["-display", "sdl,gl=on"], True
    if mode == "virtio":
        dev = "virtio-gpu-pci"
        return ["-device", dev], ["-display", "sdl"], False
    # 标准 VGA：牺牲 3D 换取最强兼容性（Android-x86 默认推荐）
    return (["-device", "VGA"] if cfg.arch == "x86_64" else ["-device", "virtio-gpu-pci"],
            ["-display", "sdl"], False)


def build_command(backend: QemuBackend, cfg: VMLaunchConfig, qmp_port: int = 0) -> list[str]:
    """构建完整的 QEMU 启动命令行（不执行）。"""
    binary = backend.system_binary(cfg.arch)
    if binary is None:
        raise RuntimeError(f"未找到 qemu-system-{cfg.arch}，请先安装 QEMU 或在设置中指定路径")

    cmd = [str(binary)]

    # ---- 机器与加速器 ----
    if cfg.arch == "x86_64":
        machine = "q35,accel=whpx:tcg" if backend.has_whpx else "q35,accel=tcg"
        cmd += ["-machine", machine, "-cpu", "max"]
    else:
        machine = "virt,accel=whpx:tcg" if backend.has_whpx else "virt,accel=tcg"
        cmd += ["-machine", machine, "-cpu", "max"]

    cmd += ["-smp", str(cfg.cpu_cores), "-m", str(cfg.ram_mb)]
    cmd += ["-name", cfg.name or "winapk"]

    if cfg.arch == "aarch64" and backend.edk2_aarch64 is not None:
        cmd += ["-bios", str(backend.edk2_aarch64)]

    # ---- 系统镜像 ----
    boot_from_cd = False
    if cfg.system_image:
        img = cfg.system_image
        if img.lower().endswith(".iso"):
            cmd += ["-drive", f"file={img},media=cdrom,readonly=on,index=2"]
            boot_from_cd = True
        else:
            cmd += ["-drive", f"file={img},format=raw,if=virtio,index=1,readonly=on"]

    # ---- 数据盘 ----
    if cfg.data_disk:
        cmd += ["-drive", f"file={cfg.data_disk},format=qcow2,if=virtio,index=0"]

    # ---- 引导顺序：有 ISO 时先光盘，否则硬盘 ----
    cmd += ["-boot", "order=d,menu=on" if boot_from_cd else "order=c,menu=on"]

    # ---- 网络：用户态 NAT + ADB 端口转发 ----
    if cfg.net_mode == "user":
        fwd = f",hostfwd=tcp::{cfg.adb_host_port}-:5555" if cfg.adb_host_port else ""
        cmd += ["-netdev", f"user,id=n0{fwd}", "-device", "virtio-net-pci,netdev=n0"]

    # ---- 显卡 ----
    gpu_dev, display_args, _gl = _pick_gpu(backend, cfg)
    cmd += gpu_dev

    # ---- 输入设备 ----
    cmd += ["-device", "qemu-xhci", "-device", "usb-tablet", "-device", "usb-kbd"]

    # ---- USB 透传（蓝牙适配器、U 盘等）----
    for dev in cfg.usb_passthrough:
        vid = str(dev.get("vendorid", "")).strip()
        pid = str(dev.get("productid", "")).strip()
        if not vid or not pid:
            continue
        v = vid if vid.startswith("0x") else f"0x{vid}"
        p = pid if pid.startswith("0x") else f"0x{pid}"
        cmd += ["-device", f"usb-host,vendorid={v},productid={p}"]

    # ---- 音频（后端自动探测，避免 wasapi 之类不存在的驱动导致启动失败）----
    if cfg.audio:
        drv = backend.best_audio_driver()
        if drv:
            cmd += ["-audiodev", f"{drv},id=snd0"]
            if cfg.arch == "x86_64":
                cmd += ["-device", "ich9-intel-hda", "-device", "hda-duplex,audiodev=snd0"]
            else:
                cmd += ["-device", "intel-hda", "-device", "hda-duplex,audiodev=snd0"]
    else:
        cmd += ["-audiodev", "none,id=snd0"]

    # ---- 快照模式 ----
    if cfg.snapshot:
        cmd += ["-snapshot"]

    # ---- QMP 控制通道 ----
    if qmp_port:
        cmd += ["-qmp", f"tcp:127.0.0.1:{qmp_port},server,nowait"]

    cmd += display_args
    cmd += cfg.extra_args
    return cmd
