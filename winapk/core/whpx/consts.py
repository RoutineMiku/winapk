"""WHPX API 常量（与 WinHvPlatform.h 对齐）。"""

from __future__ import annotations

# ---- HRESULT ----
S_OK = 0
WHV_E_UNKNOWN_CAPABILITY = 0x80370300
WHV_E_INVALID_VP_INDEX = 0x80370301
WHV_E_INVALID_PARAMETER = 0x80370302
WHV_E_INVALID_VP_REGISTER_NAME = 0x80370303
WHV_E_INVALID_PARTITION_CONFIG = 0x80370304
WHV_E_UNKNOWN_PROPERTY = 0x80370302
WHV_E_INVALID_VP_STATE = 0x80370307

# ---- 能力码 ----
WHvCapabilityCodeHypervisorPresent = 0x00000000
WHvCapabilityCodeFeatures = 0x00000001
WHvCapabilityCodeProcessorFeatures = 0x00000002
WHvCapabilityCodeProcessorClFlushSize = 0x00000003
WHvCapabilityCodeProcessorXsaveFeatures = 0x00000004
WHvCapabilityCodeProcessorClockFrequency = 0x00000005
WHvCapabilityCodeInterruptClockFrequency = 0x00000006

# ---- 分区属性码 ----
WHvPartitionPropertyCodeExtendedVmExits = 0x00000001
WHvPartitionPropertyCodeExceptionExitBitmap = 0x00000002
WHvPartitionPropertyCodeSeparateSecurityDomain = 0x00000003
WHvPartitionPropertyCodeNestedVirtualization = 0x00000004
WHvPartitionPropertyCodeX64MsrExitBitmap = 0x00000005
WHvPartitionPropertyCodeCpuVendorId = 0x00000006
WHvPartitionPropertyCodeProcessorCount = 0x00000007
WHvPartitionPropertyCodeProcessorIndex = 0x00000008
WHvPartitionPropertyCodeCpuidExitList = 0x00000009
WHvPartitionPropertyCodeCpuidResultList = 0x0000000A
WHvPartitionPropertyCodeLocalApicEmulationMode = 0x0000000B
WHvPartitionPropertyCodeProcessorFeatures = 0x0000000C
WHvPartitionPropertyCodeProcessorClFlushSize = 0x0000000D

# ---- 退出原因 ----
WHvRunVpExitReasonNone = 0x00000000
WHvRunVpExitReasonMemoryAccess = 0x00000001
WHvRunVpExitReasonX64IoPortAccess = 0x00000002
WHvRunVpExitReasonUnrecoverableException = 0x00000003
WHvRunVpExitReasonInvalidVpRegisterValue = 0x00000004
WHvRunVpExitReasonUnsupportedFeature = 0x00000005
WHvRunVpExitReasonX64InterruptWindow = 0x00000006
WHvRunVpExitReasonX64Halt = 0x00000007
WHvRunVpExitReasonX64ApicEoi = 0x00000008
WHvRunVpExitReasonX64MsrAccess = 0x00000009
WHvRunVpExitReasonX64Cpuid = 0x0000000A
WHvRunVpExitReasonException = 0x0000000B
WHvRunVpExitReasonCanceled = 0x0000000C

# ---- 寄存器名（X64）----
R_RAX, R_RCX, R_RDX, R_RBX = 0x00, 0x01, 0x02, 0x03
R_RSP, R_RBP, R_RSI, R_RDI = 0x04, 0x05, 0x06, 0x07
R_R8, R_R9, R_R10, R_R11 = 0x08, 0x09, 0x0A, 0x0B
R_R12, R_R13, R_R14, R_R15 = 0x0C, 0x0D, 0x0E, 0x0F
R_RIP = 0x10
R_RFLAGS = 0x11
R_ES, R_CS, R_SS, R_DS, R_FS, R_GS = 0x12, 0x13, 0x14, 0x15, 0x16, 0x17
R_LDTR, R_TR = 0x18, 0x19
R_IDTR, R_GDTR = 0x1A, 0x1B
R_CR0, R_CR2, R_CR3, R_CR4, R_CR8 = 0x1C, 0x1D, 0x1E, 0x1F, 0x20
R_EFER, R_TSC = 0x21, 0x22

# 段属性：真实模式代码段 / 数据段
ATTR_CODE16 = 0x9B
ATTR_DATA16 = 0x93
# 保护模式 32 位代码段（G=1, D=1, P=1, S=1, type=0xB）
ATTR_CODE32 = 0xC9B
# 保护模式 32 位数据段
ATTR_DATA32 = 0xC93
# 长模式 64 位代码段：G=1, L=1, D/B=0（bit13=L, bit14=D/B, bit15=G）
ATTR_CODE64 = 0xA09B
# 长模式下数据段忽略 L/D，沿用 32 位属性
ATTR_DATA64 = 0xC93

MAP_READ = 0x1
MAP_WRITE = 0x2
MAP_EXECUTE = 0x4


def hrstr(hr: int) -> str:
    return f"0x{hr & 0xFFFFFFFF:08X}"


ERROR_HINTS = {
    0x80370304: "分区配置无效（通常是缺少 ProcessorCount 属性支持）",
    0x80070032: "该属性在当前系统不受支持（多为未启用「Windows 虚拟机监控程序平台」功能）",
    0x80070057: "参数无效（调用顺序或缓冲区不符合 API 要求）",
    0x80370307: "虚拟处理器不存在（需先创建 vCPU）",
    0x80070006: "句柄无效（分区尚未就绪）",
}


def explain(hr: int) -> str:
    key = hr & 0xFFFFFFFF
    return ERROR_HINTS.get(key, "")
