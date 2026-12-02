"""无 GUI 的命令行启动器：直接引导 bzImage 并把串口输出打到终端。

用法：
    python -m winapk.core.whpx.run --kernel vmlinuz --initrd initrd.img
    python -m winapk.core.whpx.run --test          # 16 位实模式通路测试
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import linuxboot
from .platform import diagnose
from .selftest import _build_guest
from .vmm import WhpxPartition

TEST_MSG = b"WHPX hypervisor OK. QEMU-free path is alive.\n"


def _serial_printer(stream) -> "callable":
    def emit(text: str) -> None:
        stream.write(text)
        stream.flush()

    return emit


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="winapk-whpx", description="WHPX 自研内核启动器")
    ap.add_argument("--kernel", help="bzImage / vmlinuz 路径")
    ap.add_argument("--initrd", help="initramfs 路径（可选）")
    ap.add_argument("--cmdline", default=linuxboot.DEFAULT_CMDLINE, help="内核命令行")
    ap.add_argument("--ram", type=int, default=2048, help="客户机内存 MB（默认 2048）")
    ap.add_argument("--max-exits", type=int, default=5_000_000, help="退出次数上限")
    ap.add_argument("--test", action="store_true", help="运行 16 位实模式通路测试")
    args = ap.parse_args(argv)

    print("— 环境诊断 —")
    d = diagnose()
    print(f"WinHvPlatform.dll : {'已加载' if d.dll_loaded else '缺失'}")
    print(f"Hypervisor 运行中 : {d.hypervisor_present}")
    print(f"能力位            : 0x{d.features:016X}")
    print(f"ProcessorCount 可设: {d.processor_count_settable}")
    print(f"分区 setup        : {d.setup_ok}")
    print(f"结论              : {d.summary()}")
    for e in d.errors:
        print(f"  · {e}")
    if not d.usable:
        print("\n无法创建 WHPX 分区，先启用「Windows 虚拟机监控程序平台」并重启。")
        print("脚本：tools/enable-whpx.cmd（右键以管理员身份运行）")
        return 2

    kernel = b""
    initrd = b""
    if not args.test:
        if not args.kernel:
            ap.error("需要 --kernel，或使用 --test")
        kp = Path(args.kernel)
        if not kp.exists():
            ap.error(f"内核不存在：{kp}")
        kernel = kp.read_bytes()
        if args.initrd:
            initrd = Path(args.initrd).read_bytes()

    print(f"\n— 启动（RAM {args.ram} MB）—")
    vm = WhpxPartition(ram_mb=args.ram, log=lambda s: print(s, flush=True))
    try:
        vm.create(cpu_count=1)
        vm.map_ram()
        vm.add_vcpu(0)
        vm.io.on_console(_serial_printer(sys.stdout))

        if args.test:
            vm.write_mem(0x1000, _build_guest(TEST_MSG))
            vm.setup_real_mode(0x1000)
        else:
            layout = vm.boot_linux(kernel, cmdline=args.cmdline, initrd=initrd)
            print(
                f"[boot] 协议 {layout.header.version_str}，"
                f"装载 0x{layout.load_addr:X}，入口 0x{layout.entry:X}，"
                f"initrd 0x{layout.initrd_addr:X}（{layout.initrd_size} 字节）",
                flush=True,
            )
            print("[boot] 串口输出如下 ———\n", flush=True)

        vm.run(max_exits=args.max_exits)
        print("\n— 已停止 —")
        return 0
    except KeyboardInterrupt:
        vm.cancel()
        print("\n— 用户中断 —")
        return 130
    except Exception as e:  # noqa: BLE001
        print(f"\n[失败] {e}", file=sys.stderr)
        return 1
    finally:
        vm.close()


if __name__ == "__main__":
    raise SystemExit(main())
