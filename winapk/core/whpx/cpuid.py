"""最小但自洽的 x86-64 CPUID 模型。

部分 Windows 版本的 WinHvPlatform.dll 不导出
``WHvGetVirtualProcessorCpuidResult``，此时必须由 VMM 自己回答 CPUID。
这里的表只覆盖 Linux/Android 引导必需的叶子，保证：

  * 是 GenuineIntel，支持长模式（EDX bit29）、PAE、APIC、TSC
  * 报告 1 个逻辑核、单核拓扑
  * 不谎报 AVX/XSAVE 等需要额外上下文支持的特性
"""

from __future__ import annotations

VENDOR = b"GenuineIntel"
BRAND = b"WinApk Virtual CPU                             "
MAX_BASIC = 0x0D
MAX_EXT = 0x80000008

# 家族/型号：Family 6, Model 0x3C (Haswell 量级)，步进 3
FAMILY_MODEL = 0x0306C3

# EDX @ leaf 1
F_EDX_FPU = 1 << 0
F_EDX_TSC = 1 << 4
F_EDX_MSR = 1 << 5
F_EDX_PAE = 1 << 6
F_EDX_MCE = 1 << 7
F_EDX_CX8 = 1 << 8
F_EDX_APIC = 1 << 9
F_EDX_SEP = 1 << 11
F_EDX_MTRR = 1 << 12
F_EDX_PGE = 1 << 13
F_EDX_MCA = 1 << 14
F_EDX_CMOV = 1 << 15
F_EDX_PAT = 1 << 16
F_EDX_PSE36 = 1 << 17
F_EDX_CLFSH = 1 << 19
F_EDX_MMX = 1 << 23
F_EDX_FXSR = 1 << 24
F_EDX_SSE = 1 << 25
F_EDX_SSE2 = 1 << 26
F_EDX_HTT = 1 << 28

DEFAULT_EDX = (
    F_EDX_FPU | F_EDX_TSC | F_EDX_MSR | F_EDX_PAE | F_EDX_MCE | F_EDX_CX8
    | F_EDX_APIC | F_EDX_SEP | F_EDX_MTRR | F_EDX_PGE | F_EDX_MCA | F_EDX_CMOV
    | F_EDX_PAT | F_EDX_PSE36 | F_EDX_CLFSH | F_EDX_MMX | F_EDX_FXSR
    | F_EDX_SSE | F_EDX_SSE2
)

# ECX @ leaf 1（保守：只报 SSE3/PCLMUL/SSSE3/SSE4.1/SSE4.2/POPCNT）
F_ECX_SSE3 = 1 << 0
F_ECX_PCLMUL = 1 << 1
F_ECX_SSSE3 = 1 << 9
F_ECX_FMA = 1 << 12
F_ECX_CX16 = 1 << 13
F_ECX_SSE41 = 1 << 19
F_ECX_SSE42 = 1 << 20
F_ECX_X2APIC = 1 << 21
F_ECX_MOVBE = 1 << 22
F_ECX_POPCNT = 1 << 23
F_ECX_XSAVE = 1 << 26

DEFAULT_ECX = (
    F_ECX_SSE3 | F_ECX_PCLMUL | F_ECX_SSSE3 | F_ECX_CX16
    | F_ECX_SSE41 | F_ECX_SSE42 | F_ECX_X2APIC | F_ECX_MOVBE | F_ECX_POPCNT
)

# EDX @ 0x80000001
E_EDX_SYSCALL = 1 << 11
E_EDX_NX = 1 << 20
E_EDX_PAGE1GB = 1 << 26
E_EDX_RDTSCP = 1 << 27
E_EDX_LM = 1 << 29

# ECX @ 0x80000001
E_ECX_LAHF = 1 << 0


def _brand_chunk(index: int) -> int:
    """品牌字符串按 4 字节一段拆进 EAX/EBX/ECX/EDX（小端）。"""
    off = index * 4
    chunk = BRAND[off:off + 4].ljust(4, b" ")
    return int.from_bytes(chunk, "little")


def _vendor_dwords() -> tuple[int, int, int]:
    """vendor 串 12 字节拆成 EBX/ECX/EDX 三个 dword。"""
    return (
        int.from_bytes(VENDOR[0:4], "little"),
        int.from_bytes(VENDOR[4:8], "little"),
        int.from_bytes(VENDOR[8:12], "little"),
    )


def cpuid(leaf: int, sub: int = 0) -> tuple[int, int, int, int]:
    """返回 (EAX, EBX, ECX, EDX)。"""
    leaf &= 0xFFFFFFFF

    if leaf == 0x0:
        b, c, d = _vendor_dwords()
        return MAX_BASIC, b, c, d

    if leaf == 0x1:
        ecx = DEFAULT_ECX
        # 我们自己就是 hypervisor，置位 bit31 让客户机知道
        ecx |= 1 << 31
        return FAMILY_MODEL, 0x0000_0100, ecx, DEFAULT_EDX | F_EDX_HTT

    if leaf == 0x2:
        return 1, 0, 0, 0

    if leaf == 0x3:
        return 0, 0, 0, 0

    if leaf == 0x4:      # 确定性缓存参数：1 项，然后结束
        if sub == 0:
            # 32KB L1D，8 路，64B 行
            return 0x1C004121, 0x01C0003F, 0x0000003F, 0x00000001
        return 0, 0, 0, 0

    if leaf == 0x5:
        return 0x40, 0x40, 0x00000000, 0

    if leaf == 0x6:
        return 0x4, 0, 0, 0

    if leaf == 0x7:
        if sub == 0:
            # 保守：不报 AVX/AVX2/SMEP 等，避免内核启用需要 XSAVE 的路径
            return 0, 0, 0, 0
        return 0, 0, 0, 0

    if leaf == 0x0A:
        return 0, 0, 0, 0

    if leaf == 0x0B:     # 拓扑：1 核 1 线程
        if sub == 0:
            return 0x1, 0x1, 0x0100, 0x0
        return 0, 0x1, 0x0200, 0

    if leaf == 0x0D:
        if sub == 0:
            # 不支持 XSAVE：只报告 x87 区域
            return 0x1, 0x0, 0x0, 0
        return 0, 0, 0, 0

    if leaf == 0x80000000:
        b, c, d = _vendor_dwords()
        return MAX_EXT, b, c, d

    if leaf == 0x80000001:
        ecx = E_ECX_LAHF
        edx = E_EDX_SYSCALL | E_EDX_NX | E_EDX_PAGE1GB | E_EDX_RDTSCP | E_EDX_LM
        return FAMILY_MODEL, 0, ecx, edx

    if leaf in (0x80000002, 0x80000003, 0x80000004):
        i = leaf - 0x80000002
        return _brand_chunk(i * 4), _brand_chunk(i * 4 + 1), \
            _brand_chunk(i * 4 + 2), _brand_chunk(i * 4 + 3)

    if leaf == 0x80000005:      # L1 TLB/缓存（K8 风格）
        return 0xFF30FF10, 0xFF30FF10, 0x20020120, 0x20020120

    if leaf == 0x80000006:      # L2/L3
        return 0x02006140, 0, 0x0100C140, 0

    if leaf == 0x80000007:
        return 0, 0, 0, 0x100       # EDX bit8 = invariant TSC

    if leaf == 0x80000008:
        # 48 位物理/虚拟地址，1 核
        return 0x3030, 0, 0, 0

    return 0, 0, 0, 0


def describe() -> str:
    return (
        f"CPUID 模型：{VENDOR.decode()}，"
        f"基本叶 0x{MAX_BASIC:X}，扩展叶 0x{MAX_EXT:X}，支持长模式"
    )


if __name__ == "__main__":
    print(describe())
    l1 = cpuid(1)
    assert l1[3] & F_EDX_PAE, "leaf1 必须报告 PAE"
    l8000 = cpuid(0x80000001)
    assert l8000[3] & E_EDX_LM, "0x80000001 必须报告长模式"
    assert cpuid(0x0)[1:4] == _vendor_dwords(), "vendor 串不对"
    brand = b"".join(
        cpuid(0x80000002 + i)[j].to_bytes(4, "little")
        for i in range(3) for j in range(4)
    )
    assert brand.strip() == BRAND.strip(), brand
    print("品牌串    :", brand.decode().strip())
    print("leaf 1    :", [hex(x) for x in l1])
    print("0x80000001:", [hex(x) for x in l8000])
    print("SELFTEST PASS")
