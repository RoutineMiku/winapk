"""统一虚拟化后端注册表。

四种引擎统一入口：
  * whpx   自研 WHPX 内核（无第三方依赖）
  * qemu   QEMU（兼容性最好）
  * vbox   VirtualBox（USB / 快照完善）
  * hyperv Hyper-V（Windows 原生、性能最好）

界面只需持有 EngineRegistry，就能任意切换；每个后端自己负责诊断和能力声明。
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import qemu as qemu_core
from ..whpx import diagnose as whpx_diagnose
from .base import Backend, Capability, Cmd, Diagnosis, LaunchPlan, capabilities_text
from .hyperv import HyperVBackend
from .vbox import VirtualBoxBackend

ENGINE_ORDER = ["whpx", "qemu", "vbox", "hyperv"]

ENGINE_LABELS = {
    "whpx": "WHPX 自研内核",
    "qemu": "QEMU",
    "vbox": "VirtualBox",
    "hyperv": "Hyper-V",
}

ENGINE_HINTS = {
    "whpx": "无第三方依赖，直接用 Windows Hypervisor Platform API",
    "qemu": "兼容性最好，支持 virgl 3D、USB 透传、快照",
    "vbox": "桌面虚拟化，USB/快照完善，3D 为实验性",
    "hyperv": "Windows 原生裸机虚拟化，性能最好；需管理员且无 3D/USB",
}


class QemuEngine(Backend):
    id = "qemu"
    label = "QEMU"
    description = "兼容性最好的跨平台模拟器"

    def __init__(self, backend: qemu_core.QemuBackend) -> None:
        self.impl = backend

    def diagnose(self) -> Diagnosis:
        b = self.impl
        if not b.available:
            return Diagnosis(
                engine=self.id,
                summary="未检测到 QEMU",
                hint="把 qemu-system-x86_64.exe 等放到 "
                     f"{qemu_core.BUNDLED_QEMU_DIR}，或安装 QEMU 后重启 WinApk。",
            )
        notes = []
        if not b.has_whpx:
            notes.append("WHPX 不可用，将退回 TCG 软件模拟（很慢）")
        return Diagnosis(
            engine=self.id, installed=True, usable=True,
            summary="QEMU 可用 | " + b.summary(),
            hint="; ".join(notes),
        )

    def capabilities(self) -> dict[str, Capability]:
        b = self.impl
        return {
            "x86_64": Capability(True),
            "aarch64": Capability(b.system_aarch64 is not None,
                                  "需 qemu-system-aarch64 与 EDK2 固件"),
            "gpu_3d": Capability(b.has_virgl, "virtio-vga-gl / virgl"),
            "usb": Capability(b.has_usb_host, "usb-host"),
            "bluetooth": Capability(b.has_usb_host, "USB 蓝牙适配器透传"),
            "audio": Capability(bool(b.best_audio_driver()),
                                b.best_audio_driver() or "无可用音频后端"),
            "snapshot": Capability(True, "-snapshot"),
            "network": Capability(True, "用户态 NAT + hostfwd"),
            "performance": Capability(b.has_whpx, "仅 WHPX 加速时接近原生"),
        }

    def build_plan(self, profile) -> LaunchPlan:
        cmd = qemu_core.build_command(self.impl, profile.to_launch())
        return LaunchPlan(
            engine=self.id,
            steps=[Cmd(cmd, "启动 QEMU 虚拟机", timeout=0)],
            notes=[],
            internal=False,
            frontend="process",
            display=profile.name,
        )


class WhpxEngine(Backend):
    id = "whpx"
    label = "WHPX 自研内核"
    description = "不依赖任何第三方虚拟化软件"

    def diagnose(self) -> Diagnosis:
        d = whpx_diagnose()
        return Diagnosis(
            engine=self.id,
            installed=d.dll_loaded,
            usable=d.usable,
            summary=d.summary(),
            hint=("运行 tools/enable-whpx.cmd（管理员）并重启电脑。"
                  if d.hypervisor_present and not d.usable else ""),
            errors=list(d.errors),
        )

    def capabilities(self) -> dict[str, Capability]:
        return {
            "x86_64": Capability(True, "Linux 引导协议 2.15 已实现"),
            "aarch64": Capability(False, "尚未实现"),
            "gpu_3d": Capability(False, "virtio-gpu 尚未实现"),
            "usb": Capability(False, "尚未实现"),
            "bluetooth": Capability(False, "尚未实现"),
            "audio": Capability(False, "尚未实现"),
            "snapshot": Capability(False, "尚未实现"),
            "network": Capability(False, "virtio-net 尚未实现"),
            "performance": Capability(True, "直接调用 WHPX API"),
        }

    def build_plan(self, profile) -> LaunchPlan:
        return LaunchPlan(
            engine=self.id,
            steps=[],
            notes=[
                "自研内核通过内置控制台运行：可引导 bzImage 并输出串口日志。",
                "Android 引导链（virtio 设备 / 图形栈）仍在开发中。",
            ],
            internal=True,
            frontend="internal",
            display=profile.name,
        )


@dataclass
class EngineRegistry:
    """持有四种引擎实例，按需诊断。"""

    engines: dict[str, Backend]

    @classmethod
    def create(cls, qemu_backend: qemu_core.QemuBackend | None = None) -> "EngineRegistry":
        q = qemu_backend or qemu_core.detect_backend()
        return cls(engines={
            "whpx": WhpxEngine(),
            "qemu": QemuEngine(q),
            "vbox": VirtualBoxBackend(),
            "hyperv": HyperVBackend(),
        })

    def get(self, engine_id: str) -> Backend:
        return self.engines.get(engine_id, self.engines["whpx"])

    def items(self):
        for eid in ENGINE_ORDER:
            yield eid, self.get(eid)

    def summaries(self) -> dict[str, str]:
        return {eid: eng.diagnose().summary for eid, eng in self.items()}

    def diagnose_all(self) -> dict[str, Diagnosis]:
        return {eid: eng.diagnose() for eid, eng in self.items()}

    def capabilities(self, engine_id: str) -> dict[str, Capability]:
        return self.get(engine_id).capabilities()

    def build_plan(self, engine_id: str, profile) -> LaunchPlan:
        return self.get(engine_id).build_plan(profile)


__all__ = [
    "ENGINE_ORDER", "ENGINE_LABELS", "ENGINE_HINTS", "EngineRegistry",
    "Backend", "Capability", "Diagnosis", "LaunchPlan", "Cmd", "capabilities_text",
    "VirtualBoxBackend", "HyperVBackend", "QemuEngine", "WhpxEngine",
]
