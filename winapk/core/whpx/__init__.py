"""Windows Hypervisor Platform (WHPX) 自研虚拟机内核。

不依赖 QEMU 或任何第三方虚拟化软件，直接通过 WinHvPlatform.dll 的官方
Windows Hypervisor Platform API 创建分区、映射内存、运行虚拟处理器。

支持范围（随实现进度）：
  ✅ 分区创建与能力探测
  ✅ 客户机物理内存映射
  ✅ 虚拟处理器创建 / 寄存器读写
  ✅ 退出处理：IO 端口、MMIO、HLT、CPUID
  ✅ 16550 串口设备（控制台输出）
  ✅ CPUID 模型（DLL 缺少助手函数时自动接管）
  ✅ Linux 内核直启（boot protocol 2.15，64 位入口 + e820 + 恒等映射页表）
  ⏳ virtio-blk / virtio-net / virtio-gpu 设备模型
"""

from .platform import WhpxError, WhpxDiagnosis, diagnose, is_supported  # noqa: F401
from .vmm import WhpxPartition  # noqa: F401
