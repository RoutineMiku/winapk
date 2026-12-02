"""WHPX 分区与虚拟处理器：内存映射、寄存器、退出处理循环。"""

from __future__ import annotations

import ctypes
import struct
from ctypes import Structure, byref, c_uint32, c_uint64, c_void_p
from dataclasses import dataclass
from typing import Callable

from . import consts as C
from .devices import IoPortSpace
from .platform import RegValue, SegmentRegister, WhpxError, get_dll

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.VirtualAlloc.restype = c_void_p
kernel32.VirtualAlloc.argtypes = [c_void_p, ctypes.c_size_t, c_uint32, c_uint32]
kernel32.VirtualFree.argtypes = [c_void_p, ctypes.c_size_t, c_uint32]
kernel32.VirtualFree.restype = ctypes.c_int

MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04

EXIT_HDR_SIZE = 8
EXIT_CTX_SIZE = 512


class CpuidResult(Structure):
    _fields_ = [
        ("Eax", c_uint32), ("Ebx", c_uint32),
        ("Ecx", c_uint32), ("Edx", c_uint32),
        ("Reserved", c_uint32 * 4),
    ]


@dataclass
class ExitInfo:
    reason: int
    port: int = 0
    size: int = 0
    is_write: bool = False
    rax: int = 0
    gpa: int = 0
    gva: int = 0
    cpuid_leaf: int = 0
    cpuid_sub: int = 0
    msr: int = 0
    exception_vector: int = 0


class WhpxPartition:
    """一个 WHPX 虚拟机分区。

    生命周期：create() → setup() → map_ram() → add_vcpu() → 设置寄存器 → run()
    """

    def __init__(self, ram_mb: int = 1024, log: Callable[[str], None] | None = None) -> None:
        self.dll = get_dll()
        self.ram_size = ram_mb * 1024 * 1024
        self.handle = c_void_p()
        self.host_mem: int = 0
        self.io = IoPortSpace()
        self.log = log or (lambda s: None)
        self._exit_buf = (ctypes.c_uint8 * EXIT_CTX_SIZE)()
        self.vcpu_count = 0
        self._mem_views: dict[int, ctypes.Array] = {}
        self._cpuid_warned = False
        self._unsupported_warned = False

    # ------------------------------------------------------------ 生命周期
    def create(self, cpu_count: int = 1) -> None:
        hr = self.dll.lib.WHvCreatePartition(byref(self.handle))
        self.dll.check("WHvCreatePartition", hr)

        # ExtendedVmExits：CPUID 与 IO 端口退出交给用户态处理。
        # X64MsrExit 不开启——让 hypervisor 原生模拟 MSR（Linux 引导期大量 wrmsr）。
        exits = c_uint64(0x1 | 0x4)   # X64CpuidExit | X64IoPortExit
        hr = self.dll.lib.WHvSetPartitionProperty(
            self.handle, C.WHvPartitionPropertyCodeExtendedVmExits, byref(exits), 8
        )
        self.dll.check("WHvSetPartitionProperty(ExtendedVmExits)", hr)

        zeros = c_uint64(0)
        hr = self.dll.lib.WHvSetPartitionProperty(
            self.handle, C.WHvPartitionPropertyCodeExceptionExitBitmap, byref(zeros), 8
        )
        self.dll.check("WHvSetPartitionProperty(ExceptionExitBitmap)", hr)

        # ProcessorCount：这一步是整机是否支持自建虚拟机的关键
        prop = (c_uint64 * 2)(cpu_count, 0)
        hr = self.dll.lib.WHvSetPartitionProperty(
            self.handle, C.WHvPartitionPropertyCodeProcessorCount, prop, 16
        )
        self.dll.check("WHvSetPartitionProperty(ProcessorCount)", hr)

        hr = self.dll.lib.WHvSetupPartition(self.handle)
        self.dll.check("WHvSetupPartition", hr)
        self.log("[whpx] 分区已创建并完成 setup")

    def map_ram(self) -> None:
        if not self.host_mem:
            self.host_mem = kernel32.VirtualAlloc(
                None, self.ram_size, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE
            )
            if not self.host_mem:
                raise WhpxError("VirtualAlloc", 0x8007000E)
        hr = self.dll.lib.WHvMapGpaRange(
            self.handle, c_void_p(self.host_mem), 0, self.ram_size,
            C.MAP_READ | C.MAP_WRITE | C.MAP_EXECUTE,
        )
        self.dll.check("WHvMapGpaRange", hr)
        self._mem_views[0] = (ctypes.c_uint8 * self.ram_size).from_address(self.host_mem)
        self.log(f"[whpx] 已映射 {self.ram_size // 1024 // 1024} MB 客户机内存")

    def add_vcpu(self, index: int = 0) -> None:
        hr = self.dll.lib.WHvCreateVirtualProcessor(self.handle, index, 0)
        self.dll.check("WHvCreateVirtualProcessor", hr)
        self.vcpu_count = max(self.vcpu_count, index + 1)

    # ------------------------------------------------------------ 内存访问
    def write_mem(self, gpa: int, data: bytes) -> None:
        if gpa + len(data) > self.ram_size:
            raise ValueError("写入超出客户机内存范围")
        mem = self._mem_views[0]
        ctypes.memmove(ctypes.addressof(mem) + gpa, data, len(data))

    def read_mem(self, gpa: int, size: int) -> bytes:
        mem = self._mem_views[0]
        return ctypes.string_at(ctypes.addressof(mem) + gpa, size)

    # ------------------------------------------------------------ 寄存器
    def set_regs(self, values: dict[int, RegValue]) -> None:
        names = (c_uint32 * len(values))(*values.keys())
        regs = (RegValue * len(values))(*values.values())
        hr = self.dll.lib.WHvSetVirtualProcessorRegisters(
            self.handle, 0, names, len(values), ctypes.cast(regs, c_void_p)
        )
        self.dll.check("WHvSetVirtualProcessorRegisters", hr)

    def get_regs(self, names: list[int]) -> dict[int, RegValue]:
        out = (RegValue * len(names))()
        arr = (c_uint32 * len(names))(*names)
        hr = self.dll.lib.WHvGetVirtualProcessorRegisters(
            self.handle, 0, arr, len(names), ctypes.cast(out, c_void_p)
        )
        self.dll.check("WHvGetVirtualProcessorRegisters", hr)
        return {n: out[i] for i, n in enumerate(names)}

    def setup_real_mode(self, entry: int) -> None:
        """进入 16 位实模式，CS:IP = 0:entry。"""
        cs = RegValue(); cs.Segment = SegmentRegister(0, 0xFFFF, 0, C.ATTR_CODE16)
        ds = RegValue(); ds.Segment = SegmentRegister(0, 0xFFFF, 0, C.ATTR_DATA16)
        rip = RegValue(); rip.Reg64 = entry
        rflags = RegValue(); rflags.Reg64 = 2
        self.set_regs({
            C.R_CS: cs, C.R_DS: ds, C.R_SS: ds, C.R_ES: ds,
            C.R_RIP: rip, C.R_RFLAGS: rflags,
        })

    def enter_long_mode(
        self,
        entry: int,
        boot_params: int,
        stack_top: int,
        pml4: int,
    ) -> None:
        """按 Linux 64 位入口约定进入长模式。

        顺序很关键：先 EFER.LME，再 CR4.PAE，再 CR3，最后 CR0.PG|PE。
        """
        def reg(v: int) -> RegValue:
            r = RegValue(); r.Reg64 = v
            return r

        # 1. EFER.LME|LMA (bit8|bit10) —— 必须在开启分页前
        self.set_regs({C.R_EFER: reg(0x500)})
        # 2. CR4.PAE
        self.set_regs({C.R_CR4: reg(0x20)})
        # 3. CR3 = PML4
        self.set_regs({C.R_CR3: reg(pml4)})
        # 4. CR0.PE|PG|NE|WP
        self.set_regs({C.R_CR0: reg(0x80000011)})

        cs = RegValue(); cs.Segment = SegmentRegister(0, 0xFFFFFFFF, 0, C.ATTR_CODE64)
        ds = RegValue(); ds.Segment = SegmentRegister(0, 0xFFFFFFFF, 0, C.ATTR_DATA64)
        self.set_regs({
            C.R_CS: cs, C.R_DS: ds, C.R_ES: ds, C.R_SS: ds, C.R_FS: ds, C.R_GS: ds,
            C.R_RIP: reg(entry),
            C.R_RSP: reg(stack_top),
            C.R_RSI: reg(boot_params),
            C.R_RDX: reg(0),
            C.R_RAX: reg(0),
            C.R_RFLAGS: reg(2),
        })
        self.log(f"[whpx] 已进入长模式：RIP=0x{entry:X} RSI=0x{boot_params:X}")

    def cpuid(self, leaf: int, sub: int) -> tuple[int, int, int, int] | None:
        """优先向 hypervisor 查询；不可用时退回自带的 CPUID 模型。"""
        if self.dll.has_cpuid_helper:
            res = CpuidResult()
            hr = self.dll.lib.WHvGetVirtualProcessorCpuidResult(
                self.handle, 0, leaf, sub, byref(res)
            )
            if hr == 0:
                return res.Eax, res.Ebx, res.Ecx, res.Edx
        from . import cpuid as model

        if not self._cpuid_warned:
            self._cpuid_warned = True
            self.log(f"[whpx] DLL 无 CPUID 助手，改用内置模型（{model.describe()}）")
        return model.cpuid(leaf, sub)

    # ------------------------------------------------------------ 执行
    def run(self, max_exits: int = 100_000, stop: Callable[[], bool] | None = None) -> int:
        """运行 vCPU，直到 HLT / 停机 / 退出次数上限。返回处理的退出次数。"""
        exits = 0
        while exits < max_exits:
            if stop is not None and stop():
                break
            hr = self.dll.lib.WHvRunVirtualProcessor(
                self.handle, 0, self._exit_buf, EXIT_CTX_SIZE
            )
            if hr != 0:
                raise WhpxError("WHvRunVirtualProcessor", hr)
            info = self._parse_exit()
            exits += 1
            if info.reason == C.WHvRunVpExitReasonX64Halt:
                self.log("[whpx] 客户机执行 HLT，已停机")
                break
            if info.reason == C.WHvRunVpExitReasonCanceled:
                break
            if not self._handle_exit(info):
                self.log(f"[whpx] 未处理的退出原因 {info.reason}")
                break
        return exits

    def _parse_exit(self) -> ExitInfo:
        buf = bytes(self._exit_buf)
        reason = struct.unpack_from("<I", buf, 0)[0]
        info = ExitInfo(reason=reason)
        if reason == C.WHvRunVpExitReasonX64IoPortAccess:
            info.size = buf[EXIT_HDR_SIZE]
            access = struct.unpack_from("<I", buf, EXIT_HDR_SIZE + 4)[0]
            info.is_write = bool(access & 1)
            info.port = struct.unpack_from("<H", buf, EXIT_HDR_SIZE + 8)[0]
            info.rax = struct.unpack_from("<Q", buf, EXIT_HDR_SIZE + 16)[0]
        elif reason == C.WHvRunVpExitReasonMemoryAccess:
            info.gpa = struct.unpack_from("<Q", buf, EXIT_HDR_SIZE + 8)[0]
            info.gva = struct.unpack_from("<Q", buf, EXIT_HDR_SIZE + 0)[0]
            info.size = buf[EXIT_HDR_SIZE + 24] if len(buf) > EXIT_HDR_SIZE + 24 else 0
            info.is_write = bool(buf[EXIT_HDR_SIZE + 25] & 1) if len(buf) > EXIT_HDR_SIZE + 25 else False
        elif reason == C.WHvRunVpExitReasonX64Cpuid:
            info.cpuid_leaf = struct.unpack_from("<I", buf, EXIT_HDR_SIZE + 0)[0]
            info.cpuid_sub = struct.unpack_from("<I", buf, EXIT_HDR_SIZE + 4)[0]
        elif reason == C.WHvRunVpExitReasonX64MsrAccess:
            info.msr = struct.unpack_from("<I", buf, EXIT_HDR_SIZE + 0)[0]
        elif reason == C.WHvRunVpExitReasonException:
            info.exception_vector = struct.unpack_from("<H", buf, EXIT_HDR_SIZE + 0)[0]
        return info

    def _handle_exit(self, info: ExitInfo) -> bool:
        if info.reason == C.WHvRunVpExitReasonX64IoPortAccess:
            if info.is_write:
                self.io.write(info.port, max(info.size, 1), info.rax & 0xFFFFFFFF)
            else:
                value = self.io.read(info.port, max(info.size, 1))
                rax = RegValue(); rax.Reg64 = (info.rax & ~0xFFFFFFFF) | (value & 0xFFFFFFFF)
                self.set_regs({C.R_RAX: rax})
            return True
        if info.reason == C.WHvRunVpExitReasonX64Cpuid:
            # 由 hypervisor 给出真实 CPUID 结果，回填 RAX/RBX/RCX/RDX
            r = self.cpuid(info.cpuid_leaf, info.cpuid_sub)
            if r is None:
                if not self._cpuid_warned:
                    self._cpuid_warned = True
                    self.log("[whpx] 警告：WHvGetVirtualProcessorCpuidResult 不可用，CPUID 返回 0")
                r = (0, 0, 0, 0)
            rax = RegValue(); rax.Reg64 = r[0] & 0xFFFFFFFF
            rbx = RegValue(); rbx.Reg64 = r[1] & 0xFFFFFFFF
            rcx = RegValue(); rcx.Reg64 = r[2] & 0xFFFFFFFF
            rdx = RegValue(); rdx.Reg64 = r[3] & 0xFFFFFFFF
            self.set_regs({C.R_RAX: rax, C.R_RBX: rbx, C.R_RCX: rcx, C.R_RDX: rdx})
            return True
        if info.reason == C.WHvRunVpExitReasonX64MsrAccess:
            return True
        if info.reason == C.WHvRunVpExitReasonUnsupportedFeature:
            if not self._unsupported_warned:
                self._unsupported_warned = True
                self.log("[whpx] 客户机使用了 hypervisor 不支持的特性，已跳过")
            return True
        if info.reason == C.WHvRunVpExitReasonX64ApicEoi:
            self.io.write(0x20, 1, 0x20)   # 通知 8259 主机已处理
            return True
        if info.reason == C.WHvRunVpExitReasonNone:
            return True
        return False

    def boot_linux(self, image: bytes, cmdline: str = "", initrd: bytes = b"") -> "object":
        """装载并引导 bzImage，返回 BootLayout（调用后需 run()）。"""
        from . import linuxboot

        layout = linuxboot.install(
            self, image, cmdline=cmdline or linuxboot.DEFAULT_CMDLINE,
            initrd=initrd, progress=self.log,
        )
        self.enter_long_mode(
            entry=layout.entry,
            boot_params=layout.boot_params_addr,
            stack_top=layout.stack_top,
            pml4=linuxboot.PML4_ADDR,
        )
        return layout

    def cancel(self) -> None:
        """从其他线程中断 WHvRunVirtualProcessor，使 stop 立即生效。"""
        if self.handle.value and self.dll.has_cancel:
            try:
                self.dll.lib.WHvCancelRunVirtualProcessor(self.handle, 0, 0)
            except Exception:
                pass

    # ------------------------------------------------------------ 清理
    def close(self) -> None:
        for i in reversed(range(self.vcpu_count)):
            try:
                self.dll.lib.WHvDeleteVirtualProcessor(self.handle, i)
            except Exception:
                pass
        if self.handle.value:
            try:
                self.dll.lib.WHvDeletePartition(self.handle)
            except Exception:
                pass
            self.handle = c_void_p()
        if self.host_mem:
            kernel32.VirtualFree(c_void_p(self.host_mem), 0, MEM_RELEASE)
            self.host_mem = 0
