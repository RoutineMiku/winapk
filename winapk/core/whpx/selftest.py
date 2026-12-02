"""WHPX 自检：诊断 + 运行一个输出到串口的客户机程序。

用法：python -m winapk.core.whpx.selftest
"""

from __future__ import annotations

import sys

from .platform import diagnose
from .vmm import WhpxPartition

# 16 位实模式客户机：向 COM1 (0x3F8) 输出字符串后 HLT
GUEST_CODE = bytes([0xBA, 0xF8, 0x03])  # mov dx, 0x3F8


def _build_guest(text: bytes) -> bytes:
    code = bytes([0xBA, 0xF8, 0x03])
    for ch in text:
        code += bytes([0xB0, ch, 0xEE])  # mov al, ch ; out dx, al
    code += bytes([0xF4])                # hlt
    return code


def main() -> int:
    print("=" * 60)
    print("WHPX 自检")
    print("=" * 60)

    d = diagnose()
    print(f"WinHvPlatform.dll : {'已加载' if d.dll_loaded else '缺失'}")
    print(f"Hypervisor 运行中 : {d.hypervisor_present}")
    print(f"能力位            : 0x{d.features:016X}")
    print(f"分区已创建        : {d.partition_created}")
    print(f"ProcessorCount 可设: {d.processor_count_settable}")
    print(f"分区 setup 成功   : {d.setup_ok}")
    print(f"结论              : {d.summary()}")
    for e in d.errors:
        print(f"  · {e}")

    if not d.usable:
        print("\n[跳过执行测试] 当前环境无法创建 WHPX 分区，客户机无法运行。")
        return 2

    print("\n--- 执行测试 ---")
    lines: list[str] = []
    vm = WhpxPartition(ram_mb=16, log=print)
    try:
        vm.create(cpu_count=1)
        vm.map_ram()
        vm.add_vcpu(0)
        vm.io.on_console(lambda s: (lines.append(s), sys.stdout.write(s), sys.stdout.flush()))
        vm.write_mem(0x1000, _build_guest(b"Hello from WHPX, no QEMU!\n"))
        vm.setup_real_mode(0x1000)
        vm.run(max_exits=200)
        out = "".join(lines)
        print(f"\n串口输出: {out!r}")
        ok = out.startswith("Hello from WHPX")
        print("RESULT:", "PASS ✅" if ok else "FAIL ❌")
        return 0 if ok else 1
    except Exception as e:  # noqa: BLE001
        print(f"\n执行失败: {e}")
        return 1
    finally:
        vm.close()


if __name__ == "__main__":
    raise SystemExit(main())
