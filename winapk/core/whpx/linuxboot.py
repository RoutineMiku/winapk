"""Linux x86 引导协议（boot protocol 2.15）实现。

用于自研 WHPX 内核直接引导 bzImage，不依赖任何第三方模拟器。

采用「64 位入口」路径（xloadflags.XLF_KERNEL_64）：
  * 内核解压后的保护模式部分放到 load_addr（pref_address）
  * 构造 boot_params 零页（e820 / cmdline / initrd）
  * 构造恒等映射页表（2MB 大页），开 PAE + 长模式
  * 跳转到 kernel + 0x200，rsi = boot_params，rdx = 0

本模块纯 Python，不依赖 WinHvPlatform，便于离线单测。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Iterable

# ---------------------------------------------------------------- 内存布局
BOOT_PARAMS_ADDR = 0x10000          # 零页，必须在 640K 以下
BOOT_PARAMS_SIZE = 0x1000
CMDLINE_ADDR = 0x12000
CMDLINE_MAX = 0x1000
PML4_ADDR = 0x14000
PDPT_ADDR = 0x15000
PD_BASE = 0x16000                   # 每个 PD 4KB，覆盖 1GB
PD_COUNT = 4                        # 预留 4GB 恒等映射
STACK_TOP = 0x7F000                 # 栈顶（向下增长）
PAGE = 0x1000
LARGE_PAGE = 0x200000

DEFAULT_CMDLINE = (
    "console=ttyS0,115200 earlyprintk=serial,ttyS0 keep_bootcon "
    "panic=1 loglevel=7 ignore_loglevel"
)

# e820 类型
E820_RAM = 1
E820_RESERVED = 2

# setup_header 字段偏移（相对文件起始）
F_SETUP_SECTS = 0x1F1
F_BOOT_FLAG = 0x1FE
F_HEADER = 0x202
F_VERSION = 0x206
F_TYPE_OF_LOADER = 0x210
F_LOADFLAGS = 0x211
F_CODE32_START = 0x214
F_RAMDISK_IMAGE = 0x218
F_RAMDISK_SIZE = 0x21C
F_CMD_LINE_PTR = 0x228
F_INITRD_ADDR_MAX = 0x22C
F_KERNEL_ALIGNMENT = 0x230
F_RELOCATABLE = 0x234
F_XLOADFLAGS = 0x236
F_CMDLINE_SIZE = 0x238
F_PREF_ADDRESS = 0x258
F_INIT_SIZE = 0x260

HDR_MAGIC = b"HdrS"
BOOT_FLAG = 0xAA55
XLF_KERNEL_64 = 1 << 1
LOADED_HIGH = 1 << 0


class BootError(RuntimeError):
    """镜像不符合 Linux 引导协议。"""


@dataclass
class BootHeader:
    version: int = 0
    setup_sects: int = 4
    loadflags: int = 0
    xloadflags: int = 0
    pref_address: int = 0x100000
    init_size: int = 0
    kernel_alignment: int = 0x100000
    relocatable: bool = False
    cmdline_size: int = 2048
    initrd_addr_max: int = 0x37FFFFFF
    payload_offset: int = 0        # 保护模式内核在文件中的偏移
    payload_size: int = 0

    @property
    def supports_64bit(self) -> bool:
        return bool(self.xloadflags & XLF_KERNEL_64)

    @property
    def version_str(self) -> str:
        return f"{self.version >> 8}.{self.version & 0xFF}"


def parse_header(data: bytes) -> BootHeader:
    """解析 bzImage 的 setup_header。"""
    if len(data) < 0x270:
        raise BootError("文件太小，不是 bzImage")
    if struct.unpack_from("<H", data, F_BOOT_FLAG)[0] != BOOT_FLAG:
        raise BootError("缺少 0xAA55 引导标志（不是 x86 内核镜像）")
    if data[F_HEADER:F_HEADER + 4] != HDR_MAGIC:
        raise BootError('缺少 "HdrS" 头标识（不是 Linux 内核镜像）')

    setup_sects = data[F_SETUP_SECTS] or 4
    hdr = BootHeader(
        version=struct.unpack_from("<H", data, F_VERSION)[0],
        setup_sects=setup_sects,
        loadflags=data[F_LOADFLAGS],
        xloadflags=struct.unpack_from("<H", data, F_XLOADFLAGS)[0],
        pref_address=struct.unpack_from("<Q", data, F_PREF_ADDRESS)[0],
        init_size=struct.unpack_from("<I", data, F_INIT_SIZE)[0],
        kernel_alignment=struct.unpack_from("<I", data, F_KERNEL_ALIGNMENT)[0] or 0x100000,
        relocatable=bool(data[F_RELOCATABLE]),
        cmdline_size=struct.unpack_from("<I", data, F_CMDLINE_SIZE)[0] or 2048,
        initrd_addr_max=struct.unpack_from("<I", data, F_INITRD_ADDR_MAX)[0] or 0x37FFFFFF,
    )
    hdr.payload_offset = (setup_sects + 1) * 512
    hdr.payload_size = len(data) - hdr.payload_offset
    if hdr.payload_size <= 0:
        raise BootError("镜像中没有保护模式内核数据")
    return hdr


# ---------------------------------------------------------------- e820
def build_e820(ram_bytes: int, extra: Iterable[tuple[int, int, int]] = ()) -> list:
    """构造 e820 表：低端内存 + 高端内存 + 保留区。"""
    entries: list[tuple[int, int, int]] = [
        (0x0, 0x9FC00, E820_RAM),                  # 640K 以下
        (0x9FC00, 0x400, E820_RESERVED),           # EBDA
        (0xF0000, 0x10000, E820_RESERVED),         # BIOS ROM
        (0x100000, ram_bytes - 0x100000, E820_RAM),  # 1MB 以上
    ]
    entries.extend(extra)
    return sorted(entries, key=lambda e: e[0])


# ---------------------------------------------------------------- 零页
def build_boot_params(
    hdr: BootHeader,
    ram_bytes: int,
    cmdline: str,
    initrd_addr: int = 0,
    initrd_size: int = 0,
    e820: list | None = None,
) -> bytes:
    """构造 4KB 的 boot_params（零页）。"""
    page = bytearray(BOOT_PARAMS_SIZE)

    # e820：计数在 0x1E0，表在 0x2D0，每项 20 字节
    entries = e820 if e820 is not None else build_e820(ram_bytes)
    if len(entries) > 128:
        raise BootError("e820 项超过 128 个")
    page[0x1E0] = len(entries)
    for i, (addr, size, typ) in enumerate(entries):
        struct.pack_into("<QQI", page, 0x2D0 + i * 20, addr, size, typ)

    # 复制原始 setup_header（保证内核看到的自描述字段一致）
    page[F_SETUP_SECTS] = hdr.setup_sects
    struct.pack_into("<H", page, F_BOOT_FLAG, BOOT_FLAG)
    page[F_HEADER:F_HEADER + 4] = HDR_MAGIC
    struct.pack_into("<H", page, F_VERSION, hdr.version)
    page[F_TYPE_OF_LOADER] = 0xFF                     # 未知加载器
    page[F_LOADFLAGS] = hdr.loadflags | LOADED_HIGH
    struct.pack_into("<H", page, F_XLOADFLAGS, hdr.xloadflags)
    struct.pack_into("<I", page, F_CODE32_START, hdr.pref_address)
    struct.pack_into("<I", page, F_CMDLINE_SIZE, CMDLINE_MAX)
    struct.pack_into("<I", page, F_INITRD_ADDR_MAX, hdr.initrd_addr_max)
    struct.pack_into("<I", page, F_KERNEL_ALIGNMENT, hdr.kernel_alignment)
    page[F_RELOCATABLE] = 1 if hdr.relocatable else 0
    struct.pack_into("<Q", page, F_PREF_ADDRESS, hdr.pref_address)
    struct.pack_into("<I", page, F_INIT_SIZE, hdr.init_size)

    # cmdline / initrd 物理地址
    struct.pack_into("<I", page, F_CMD_LINE_PTR, CMDLINE_ADDR)
    struct.pack_into("<I", page, F_RAMDISK_IMAGE, initrd_addr)
    struct.pack_into("<I", page, F_RAMDISK_SIZE, initrd_size)

    # screen_info：无 VGA，走串口
    page[0x00:0x02] = struct.pack("<H", 0)            # orig_x/orig_y
    page[0x06] = 3                                    # orig_video_lines (粗略)
    page[0x07] = 80                                   # orig_video_cols
    return bytes(page)


# ---------------------------------------------------------------- 页表
def build_page_tables(ram_bytes: int, pd_count: int = PD_COUNT) -> dict[int, bytes]:
    """构造恒等映射页表（2MB 大页）。返回 {物理地址: 4KB 内容}。"""
    tables: dict[int, bytes] = {}

    pml4 = bytearray(PAGE)
    pdpt = bytearray(PAGE)
    struct.pack_into("<Q", pml4, 0, PDPT_ADDR | 0x3)  # P|RW
    tables[PML4_ADDR] = bytes(pml4)

    # PDPT 每项指向一个 PD（1GB/项），共 pd_count 个
    for i in range(min(pd_count, 512)):
        pd_addr = PD_BASE + i * PAGE
        struct.pack_into("<Q", pdpt, i * 8, pd_addr | 0x3)
        pd = bytearray(PAGE)
        for j in range(512):
            base = i * 0x40000000 + j * LARGE_PAGE
            # P|RW|PS(bit7)
            struct.pack_into("<Q", pd, j * 8, base | 0x83)
        tables[pd_addr] = bytes(pd)
    tables[PDPT_ADDR] = bytes(pdpt)
    return tables


# ---------------------------------------------------------------- 安装
@dataclass
class BootLayout:
    """引导装载完成后各区域的实际地址，便于日志与调试。"""

    load_addr: int = 0
    entry: int = 0
    boot_params_addr: int = BOOT_PARAMS_ADDR
    cmdline_addr: int = CMDLINE_ADDR
    initrd_addr: int = 0
    initrd_size: int = 0
    stack_top: int = STACK_TOP
    header: BootHeader = field(default_factory=BootHeader)


def choose_load_addr(hdr: BootHeader, ram_bytes: int) -> int:
    """决定内核解压后落地的物理地址。"""
    addr = hdr.pref_address or 0x100000
    if addr < 0x100000:
        addr = 0x100000
    align = max(hdr.kernel_alignment, PAGE)
    addr = (addr + align - 1) & ~(align - 1)
    need = hdr.init_size or hdr.payload_size
    if addr + need > ram_bytes:
        raise BootError(
            f"内核需要 {(addr + need) // 1024 // 1024} MB 内存，"
            f"当前仅分配 {ram_bytes // 1024 // 1024} MB"
        )
    return addr


def install(
    vm,
    image: bytes,
    cmdline: str = DEFAULT_CMDLINE,
    initrd: bytes = b"",
    progress=None,
) -> BootLayout:
    """把内核装载进 WhpxPartition（需要已 map_ram）。

    返回 BootLayout；随后调用 vm.enter_long_mode(layout.entry, ...) 启动。
    """
    hdr = parse_header(image)
    ram = vm.ram_size
    load_addr = choose_load_addr(hdr, ram)

    initrd_addr = 0
    if initrd:
        if len(initrd) > hdr.initrd_addr_max:
            raise BootError("initrd 超过 initrd_addr_max")
        end = (load_addr + hdr.payload_size + PAGE - 1) & ~(PAGE - 1)
        initrd_addr = end
        if initrd_addr + len(initrd) > ram:
            raise BootError("initrd 放不进客户机内存")

    # 1. 内核保护模式部分
    payload = image[hdr.payload_offset:]
    vm.write_mem(load_addr, payload)
    if progress:
        progress(f"内核已装载到 0x{load_addr:X}（{len(payload)//1024} KB）")

    # 2. 命令行
    cmd = cmdline.encode("utf-8")[: CMDLINE_MAX - 1] + b"\0"
    vm.write_mem(CMDLINE_ADDR, cmd)

    # 3. 零页
    e820 = build_e820(ram)
    bp = build_boot_params(hdr, ram, cmdline, initrd_addr, len(initrd), e820)
    vm.write_mem(BOOT_PARAMS_ADDR, bp)

    # 4. 页表
    for addr, content in build_page_tables(ram).items():
        if addr + len(content) <= ram:
            vm.write_mem(addr, content)

    # 5. initrd
    if initrd:
        vm.write_mem(initrd_addr, initrd)

    return BootLayout(
        load_addr=load_addr,
        entry=load_addr + 0x200,
        initrd_addr=initrd_addr,
        initrd_size=len(initrd),
        header=hdr,
    )


# ---------------------------------------------------------------- 自测
def _synthesize_bzimage(payload: bytes = b"\x90" * 4096) -> bytes:
    """造一个最小的、字段合法的 bzImage 用于离线单测。"""
    setup = bytearray(4 * 512)          # setup_sects = 4
    setup[F_SETUP_SECTS] = 4
    struct.pack_into("<H", setup, F_BOOT_FLAG, BOOT_FLAG)
    setup[F_HEADER:F_HEADER + 4] = HDR_MAGIC
    struct.pack_into("<H", setup, F_VERSION, 0x020F)      # 2.15
    setup[F_LOADFLAGS] = LOADED_HIGH
    struct.pack_into("<H", setup, F_XLOADFLAGS, XLF_KERNEL_64)
    setup[F_RELOCATABLE] = 1
    struct.pack_into("<I", setup, F_KERNEL_ALIGNMENT, 0x200000)
    struct.pack_into("<Q", setup, F_PREF_ADDRESS, 0x1000000)
    struct.pack_into("<I", setup, F_INIT_SIZE, 0x800000)
    struct.pack_into("<I", setup, F_CMDLINE_SIZE, 2048)
    return bytes(setup) + payload


class _FakeVM:
    """离线测试用的假分区：只做内存读写。"""

    def __init__(self, ram_bytes: int) -> None:
        self.ram_size = ram_bytes
        self.mem = bytearray(ram_bytes)

    def write_mem(self, gpa: int, data: bytes) -> None:
        self.mem[gpa:gpa + len(data)] = data

    def read_mem(self, gpa: int, size: int) -> bytes:
        return bytes(self.mem[gpa:gpa + size])


def _main() -> int:
    img = _synthesize_bzimage()
    hdr = parse_header(img)
    print("=== Linux 引导协议自测 ===")
    print(f"版本        : {hdr.version_str}")
    print(f"setup_sects : {hdr.setup_sects}")
    print(f"64 位入口   : {hdr.supports_64bit}")
    print(f"pref_address: 0x{hdr.pref_address:X}")
    print(f"init_size   : {hdr.init_size // 1024 // 1024} MB")
    print(f"payload     : {hdr.payload_size} 字节 @ 0x{hdr.payload_offset:X}")

    ram = 512 * 1024 * 1024
    load = choose_load_addr(hdr, ram)
    print(f"落地区域    : 0x{load:X}")

    bp = build_boot_params(hdr, ram, DEFAULT_CMDLINE)
    assert len(bp) == BOOT_PARAMS_SIZE
    assert bp[0x1E0] == 4, "e820 项数不对"
    assert struct.unpack_from("<Q", bp, 0x258)[0] == hdr.pref_address
    assert bp[F_HEADER:F_HEADER + 4] == HDR_MAGIC
    print(f"零页        : {len(bp)} 字节，e820 {bp[0x1E0]} 项，magic OK")

    tables = build_page_tables(ram)
    assert len(tables) == 2 + min(PD_COUNT, 512)
    pml4 = tables[PML4_ADDR]
    assert struct.unpack_from("<Q", pml4, 0)[0] == PDPT_ADDR | 3
    pd0 = struct.unpack_from("<Q", tables[PD_BASE], 256 * 8)[0]
    assert pd0 == 0x20000000 | 0x83, f"PD 大页项异常 {pd0:#x}"
    print(f"页表        : {len(tables)} 张 4KB 表，恒等映射 0~{PD_COUNT}GB，大页项 OK")

    # 完整装载流程（用假分区验证落点）
    vm = _FakeVM(ram)
    initrd = b"\x1f\x8b" + b"initramfs" * 100
    layout = install(vm, img, initrd=initrd)
    assert vm.read_mem(layout.load_addr, 4) == b"\x90\x90\x90\x90", "内核未落到 load_addr"
    assert vm.read_mem(PML4_ADDR, 8) == struct.pack("<Q", PDPT_ADDR | 3), "PML4 未落地"
    assert vm.read_mem(CMDLINE_ADDR, 8).startswith(b"console="), "cmdline 未落地"
    assert vm.read_mem(BOOT_PARAMS_ADDR + F_HEADER, 4) == HDR_MAGIC, "零页未落地"
    assert vm.read_mem(layout.initrd_addr, 2) == b"\x1f\x8b", "initrd 未落地"
    bp2 = vm.read_mem(BOOT_PARAMS_ADDR, BOOT_PARAMS_SIZE)
    assert struct.unpack_from("<I", bp2, F_RAMDISK_IMAGE)[0] == layout.initrd_addr
    assert struct.unpack_from("<I", bp2, F_RAMDISK_SIZE)[0] == len(initrd)
    assert struct.unpack_from("<I", bp2, F_CMD_LINE_PTR)[0] == CMDLINE_ADDR
    print(f"装载验证    : 内核/零页/页表/cmdline/initrd 落点全部正确")
    print(f"initrd 落点 : 0x{layout.initrd_addr:X}（{len(initrd)} 字节）")
    print(f"入口地址    : 0x{layout.entry:X}")
    print("\nSELFTEST PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
