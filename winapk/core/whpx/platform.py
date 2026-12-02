"""WinHvPlatform.dll 的 ctypes 绑定与可用性诊断。"""

from __future__ import annotations

import ctypes
from ctypes import (
    POINTER, Structure, Union, byref, c_int, c_uint8, c_uint16, c_uint32,
    c_uint64, c_void_p,
)
from dataclasses import dataclass, field

from . import consts as C


class WhpxError(RuntimeError):
    """WHPX 调用失败，携带 HRESULT 与可读解释。"""

    def __init__(self, api: str, hr: int) -> None:
        self.api = api
        self.hr = hr & 0xFFFFFFFF
        hint = C.explain(self.hr)
        super().__init__(f"{api} 失败：{C.hrstr(self.hr)}" + (f"（{hint}）" if hint else ""))


class SegmentRegister(Structure):
    _fields_ = [
        ("Base", c_uint64),
        ("Limit", c_uint32),
        ("Selector", c_uint16),
        ("Attributes", c_uint16),
    ]


class RegValue(Union):
    _fields_ = [
        ("Reg64", c_uint64),
        ("Reg128", c_uint64 * 2),
        ("Segment", SegmentRegister),
        ("Raw", c_uint8 * 16),
    ]


@dataclass
class WhpxDiagnosis:
    dll_loaded: bool = False
    hypervisor_present: bool = False
    features: int = 0
    partition_created: bool = False
    processor_count_settable: bool = False
    setup_ok: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.dll_loaded and self.hypervisor_present and self.setup_ok

    def summary(self) -> str:
        if self.usable:
            return "WHPX 可用：可以创建虚拟机分区"
        if not self.dll_loaded:
            return "缺少 WinHvPlatform.dll"
        if not self.hypervisor_present:
            return "Hypervisor 未运行：需启用虚拟化与 VBS/虚拟机平台"
        if not self.processor_count_settable:
            return (
                "Hypervisor 在运行，但分区属性不受支持——"
                "需要在「启用或关闭 Windows 功能」中勾选「Windows 虚拟机监控程序平台」并重启"
            )
        return "分区创建失败，请查看详细错误"


def _bind_optional(lib, name: str, argtypes: list) -> bool:
    """绑定可能不存在的导出函数；不存在时返回 False 而不是抛异常。"""
    try:
        fn = getattr(lib, name)
    except AttributeError:
        return False
    fn.argtypes = argtypes
    fn.restype = c_int
    return True


class _Dll:
    """WinHvPlatform.dll 的懒加载封装。"""

    def __init__(self) -> None:
        self.lib = ctypes.WinDLL("WinHvPlatform.dll")
        self.has_cpuid_helper = False
        self.has_cancel = False
        L = self.lib
        L.WHvGetCapability.argtypes = [c_uint32, c_void_p, c_uint32, POINTER(c_uint32)]
        L.WHvGetCapability.restype = c_int
        L.WHvCreatePartition.argtypes = [POINTER(c_void_p)]
        L.WHvCreatePartition.restype = c_int
        L.WHvDeletePartition.argtypes = [c_void_p]
        L.WHvDeletePartition.restype = c_int
        L.WHvSetPartitionProperty.argtypes = [c_void_p, c_uint32, c_void_p, c_uint32]
        L.WHvSetPartitionProperty.restype = c_int
        L.WHvGetPartitionProperty.argtypes = [
            c_void_p, c_uint32, c_void_p, c_uint32, POINTER(c_uint32)
        ]
        L.WHvGetPartitionProperty.restype = c_int
        L.WHvSetupPartition.argtypes = [c_void_p]
        L.WHvSetupPartition.restype = c_int
        L.WHvMapGpaRange.argtypes = [c_void_p, c_void_p, c_uint64, c_uint64, c_uint32]
        L.WHvMapGpaRange.restype = c_int
        L.WHvUnmapGpaRange.argtypes = [c_void_p, c_uint64, c_uint64]
        L.WHvUnmapGpaRange.restype = c_int
        L.WHvCreateVirtualProcessor.argtypes = [c_void_p, c_uint32, c_uint32]
        L.WHvCreateVirtualProcessor.restype = c_int
        L.WHvDeleteVirtualProcessor.argtypes = [c_void_p, c_uint32]
        L.WHvDeleteVirtualProcessor.restype = c_int
        L.WHvRunVirtualProcessor.argtypes = [c_void_p, c_uint32, c_void_p, c_uint32]
        L.WHvRunVirtualProcessor.restype = c_int
        L.WHvSetVirtualProcessorRegisters.argtypes = [
            c_void_p, c_uint32, POINTER(c_uint32), c_uint32, c_void_p
        ]
        L.WHvSetVirtualProcessorRegisters.restype = c_int
        L.WHvGetVirtualProcessorRegisters.argtypes = [
            c_void_p, c_uint32, POINTER(c_uint32), c_uint32, c_void_p
        ]
        L.WHvGetVirtualProcessorRegisters.restype = c_int

        # 以下函数在部分 Windows 版本/精简 DLL 中不存在，绑定失败时降级
        self.has_cpuid_helper = _bind_optional(
            L, "WHvGetVirtualProcessorCpuidResult",
            [c_void_p, c_uint32, c_uint32, c_uint32, c_void_p],
        )
        self.has_cancel = _bind_optional(
            L, "WHvCancelRunVirtualProcessor", [c_void_p, c_uint32, c_uint32]
        )

    def check(self, name: str, hr: int) -> None:
        if hr != 0:
            raise WhpxError(name, hr)


_dll: _Dll | None = None


def get_dll() -> _Dll:
    global _dll
    if _dll is None:
        _dll = _Dll()
    return _dll


def diagnose(keep_probe_partition: bool = False) -> WhpxDiagnosis:
    """完整探测 WHPX 是否可用于自建虚拟机。

    结论会明确指出到底缺什么，避免"看起来支持、实际跑不动"。
    """
    d = WhpxDiagnosis()
    try:
        dll = get_dll()
        d.dll_loaded = True
    except OSError as e:
        d.errors.append(f"加载 WinHvPlatform.dll 失败：{e}")
        return d

    # 1. hypervisor 是否在运行
    buf = c_uint32(0)
    written = c_uint32(0)
    dll.lib.WHvGetCapability(
        C.WHvCapabilityCodeHypervisorPresent, byref(buf), 4, byref(written)
    )
    d.hypervisor_present = bool(buf.value)

    # 2. 能力位
    feats = (c_uint8 * 16)()
    if dll.lib.WHvGetCapability(
        C.WHvCapabilityCodeFeatures, feats, 16, byref(written)
    ) == 0:
        d.features = int.from_bytes(bytes(feats[:8]), "little")

    # 3. 真正创建分区并尝试配置 —— 这是决定性测试
    part = c_void_p()
    hr = dll.lib.WHvCreatePartition(byref(part))
    if hr != 0:
        d.errors.append(f"WHvCreatePartition: {C.hrstr(hr)}")
        return d
    d.partition_created = True

    prop = (c_uint64 * 2)(1, 0)   # ProcessorCount = 1，16 字节对齐缓冲
    hr = dll.lib.WHvSetPartitionProperty(
        part, C.WHvPartitionPropertyCodeProcessorCount, prop, 16
    )
    d.processor_count_settable = hr == 0
    if hr != 0:
        d.errors.append(
            f"WHvSetPartitionProperty(ProcessorCount): {C.hrstr(hr)} — {C.explain(hr)}"
        )

    if d.processor_count_settable:
        hr = dll.lib.WHvSetupPartition(part)
        d.setup_ok = hr == 0
        if hr != 0:
            d.errors.append(f"WHvSetupPartition: {C.hrstr(hr)} — {C.explain(hr)}")

    if not keep_probe_partition:
        dll.lib.WHvDeletePartition(part)
    return d


def is_supported() -> bool:
    """轻量判断：能否用 WHPX 创建虚拟机（会做一次完整探测）。"""
    try:
        return diagnose().usable
    except Exception:
        return False
