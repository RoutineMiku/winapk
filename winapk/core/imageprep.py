"""镜像准备：格式识别、解压（zip/xz/gz）、Android sparse → raw 转换。

Android 手机/GSI 镜像常见形态：
  *.iso            可直接光驱引导（Android-x86 / Bliss OS）
  *.img            raw 磁盘镜像
  *.img.xz / .gz   压缩后的 raw 镜像
  *.zip            内含 img/iso
  sparse image     Android 快速刷机格式，头部魔数 0x3AFF26ED，需转 raw 才能被 QEMU 识别
"""

from __future__ import annotations

import gzip
import lzma
import shutil
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4

IMAGE_SUFFIXES = {".img", ".iso", ".bin", ".raw"}
ARCHIVE_SUFFIXES = {".xz", ".gz", ".zip"}

Progress = Callable[[int, int, str], None]  # (done_bytes, total_bytes, stage)


@dataclass
class ImageInfo:
    path: Path
    kind: str            # iso | raw | sparse | xz | gz | zip | unknown
    size_mb: float
    bootable: bool       # 是否能直接被 QEMU 引导
    note: str


def sniff(path: Path) -> str:
    """通过魔数判断镜像类型。"""
    suffix = path.suffix.lower()
    try:
        with open(path, "rb") as f:
            head = f.read(16)
            if head[:4] == b"PK\x03\x04":
                return "zip"
            if head[:2] == b"\x1f\x8b":
                return "gz"
            if head[:6] == b"\xfd7zXZ\x00":
                return "xz"
            if len(head) >= 4 and struct.unpack("<I", head[:4])[0] == SPARSE_MAGIC:
                return "sparse"
            if suffix == ".iso":
                f.seek(0x8001)
                if f.read(5) == b"CD001":
                    return "iso"
                return "unknown"
            if suffix in (".img", ".bin", ".raw"):
                return "raw"
    except OSError:
        pass
    return "unknown"


def inspect(path: str | Path) -> ImageInfo:
    p = Path(path)
    if not p.exists():
        return ImageInfo(p, "unknown", 0.0, False, "文件不存在")
    kind = sniff(p)
    size_mb = p.stat().st_size / 1024 / 1024
    notes = {
        "iso": "可引导 ISO（Android-x86 / Bliss OS 等），将作为光盘启动",
        "raw": "raw 磁盘镜像，可作为系统盘引导（需包含 boot 分区）",
        "sparse": "Android sparse 镜像，启动前会自动转换为 raw",
        "xz": "xz 压缩镜像，启动前会自动解压",
        "gz": "gzip 压缩镜像，启动前会自动解压",
        "zip": "zip 压缩包，会自动提取其中的 img/iso",
        "unknown": "无法识别的格式，可能不是安卓镜像",
    }
    bootable = kind in ("iso", "raw", "sparse", "xz", "gz", "zip")
    return ImageInfo(p, kind, size_mb, bootable, notes[kind])


def _convert_sparse(src: Path, dst: Path, progress: Progress | None = None) -> None:
    """Android sparse image → raw（等价于 simg2img）。"""
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        header = fi.read(28)
        magic, major, minor, file_hdr_sz, chunk_hdr_sz, blk_sz, total_blks, total_chunks, _crc = \
            struct.unpack("<IHHHHIIII", header)
        if magic != SPARSE_MAGIC:
            raise ValueError("不是有效的 Android sparse image")

        total_bytes = total_blks * blk_sz
        written = 0
        for idx in range(total_chunks):
            chunk = fi.read(chunk_hdr_sz)
            if len(chunk) < 12:
                break
            ctype, _res, chunk_sz, total_sz = struct.unpack("<HHII", chunk[:12])
            data_len = total_sz - chunk_hdr_sz
            if ctype == CHUNK_RAW:
                remaining = chunk_sz * blk_sz
                while remaining:
                    buf = fi.read(min(remaining, 1 << 20))
                    if not buf:
                        break
                    fo.write(buf)
                    remaining -= len(buf)
                    written += len(buf)
            elif ctype == CHUNK_FILL:
                pattern = fi.read(4)
                if len(pattern) < 4:
                    break
                unit = pattern * (blk_sz // 4) if blk_sz >= 4 else pattern
                repeat = chunk_sz
                block = unit[:blk_sz]
                for _ in range(repeat):
                    fo.write(block)
                    written += len(block)
                # 剩余 data_len 中未被消费的填充数据（若有）跳过
                skip = data_len - 4
                if skip > 0:
                    fi.read(skip)
            elif ctype == CHUNK_DONT_CARE:
                zeros = b"\x00" * (1 << 20)
                remaining = chunk_sz * blk_sz
                while remaining:
                    n = min(remaining, len(zeros))
                    fo.write(zeros[:n])
                    remaining -= n
                    written += n
            elif ctype == CHUNK_CRC32:
                fi.read(4)
            if progress:
                progress(min(written, total_bytes), total_bytes, f"转换 sparse 分块 {idx + 1}/{total_chunks}")
    if progress:
        progress(total_bytes, total_bytes, "转换完成")


def _decompress(src: Path, dst: Path, kind: str, progress: Progress | None = None) -> None:
    opener = gzip.open if kind == "gz" else lzma.open
    total = src.stat().st_size
    done = 0
    with opener(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            buf = fi.read(1 << 22)
            if not buf:
                break
            fo.write(buf)
            done += len(buf)
            if progress:
                # 压缩流无法精确得知解压后大小，用压缩进度估算
                progress(min(int(done / 8), total), total, f"解压中（已输出 {done / 1024 / 1024:.0f} MB）")
    if progress:
        progress(total, total, "解压完成")


def _extract_zip(src: Path, workdir: Path, progress: Progress | None = None) -> Path:
    with zipfile.ZipFile(src) as zf:
        candidates = [
            n for n in zf.namelist()
            if Path(n).suffix.lower() in IMAGE_SUFFIXES and not n.endswith("/")
        ]
        if not candidates:
            raise ValueError("压缩包内没有找到 .img / .iso 镜像文件")
        # 取最大者（通常就是系统镜像）
        target = max(candidates, key=lambda n: zf.getinfo(n).file_size)
        info = zf.getinfo(target)
        out = workdir / Path(target).name
        with zf.open(info) as fi, open(out, "wb") as fo:
            done = 0
            while True:
                buf = fi.read(1 << 22)
                if not buf:
                    break
                fo.write(buf)
                done += len(buf)
                if progress:
                    progress(done, info.file_size, f"解压 {Path(target).name}")
        return out


def prepare_image(
    path: str | Path,
    workdir: str | Path,
    progress: Progress | None = None,
) -> Path:
    """把任意格式镜像准备成 QEMU 可直接引导的文件，返回最终路径。"""
    src = Path(path)
    wd = Path(workdir)
    wd.mkdir(parents=True, exist_ok=True)
    kind = sniff(src)

    if kind == "zip":
        src = _extract_zip(src, wd, progress)
        kind = sniff(src)

    if kind == "gz":
        out = src.with_suffix("")
        if not out.exists():
            _decompress(src, out, "gz", progress)
        return out

    if kind == "xz":
        out = src.with_suffix("")
        if not out.exists():
            _decompress(src, out, "xz", progress)
        return out

    if kind == "sparse":
        out = wd / (src.stem + ".raw.img")
        _convert_sparse(src, out, progress)
        return out

    return src


def free_space_gb(path: Path) -> float:
    try:
        return shutil.disk_usage(path).free / 1024 ** 3
    except OSError:
        return 0.0
