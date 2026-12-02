"""后端抽象层：所有虚拟化引擎共用的诊断、能力与启动计划模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Capability:
    """某项设备能力的支持情况。"""

    supported: bool
    note: str = ""


CAPABILITY_LABELS = {
    "x86_64": "x86_64 系统",
    "aarch64": "ARM64 系统",
    "gpu_3d": "3D 显卡加速",
    "usb": "USB 设备透传",
    "bluetooth": "蓝牙适配器",
    "audio": "音频",
    "snapshot": "快照",
    "network": "网络 / ADB 端口转发",
    "performance": "接近原生的性能",
}


@dataclass
class Diagnosis:
    """引擎可用性诊断结果。"""

    engine: str
    installed: bool = False
    usable: bool = False
    summary: str = ""
    hint: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def state(self) -> str:
        if self.usable:
            return "可用"
        if self.installed:
            return "已安装但未就绪"
        return "未安装"


@dataclass
class Cmd:
    """一步可执行命令。"""

    argv: list[str]
    description: str = ""
    optional: bool = False        # 失败时忽略（例如 VM 已存在）
    timeout: int = 60


@dataclass
class LaunchPlan:
    """后端无关的启动计划。

    steps 按顺序执行；stop/poll 用于外部虚拟机（VBox/Hyper-V）的生命周期管理。
    """

    engine: str
    steps: list[Cmd] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    stop: Cmd | None = None
    poll: Cmd | None = None
    internal: bool = False        # WHPX 自研内核：由内置控制台接管
    frontend: str = "process"     # process | external
    display: str = ""


class Backend:
    """所有引擎实现的基类（鸭子类型即可，不强依赖继承）。"""

    id: str = ""
    label: str = ""
    description: str = ""

    def diagnose(self) -> Diagnosis:  # pragma: no cover - 抽象方法
        raise NotImplementedError

    def capabilities(self) -> dict[str, Capability]:  # pragma: no cover
        raise NotImplementedError

    def build_plan(self, profile: Any) -> LaunchPlan:  # pragma: no cover
        raise NotImplementedError

    def summary(self) -> str:
        d = self.diagnose()
        return d.summary

    @property
    def available(self) -> bool:
        return self.diagnose().usable


def capabilities_text(caps: dict[str, Capability]) -> str:
    """把能力矩阵渲染成易读的多行文本。"""
    lines = []
    for key, label in CAPABILITY_LABELS.items():
        cap = caps.get(key)
        if cap is None:
            continue
        mark = "✅" if cap.supported else "❌"
        line = f"{mark} {label}"
        if cap.note:
            line += f" — {cap.note}"
        lines.append(line)
    return "\n".join(lines)
