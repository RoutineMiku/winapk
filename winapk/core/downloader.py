"""镜像下载器：支持断点续传、重定向跟随、进度与速度上报。"""

from __future__ import annotations

import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from PySide6.QtCore import QThread, Signal

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) winapk/0.2"


def _filename_from_url(url: str, fallback: str) -> str:
    """从 URL（含 Content-Disposition 之外的路径）推断文件名。"""
    path = url.split("?")[0].rstrip("/")
    name = path.rsplit("/", 1)[-1]
    if not name or "." not in name:
        name = fallback
    return re.sub(r'[\\/:*?"<>|]', "_", name)


class DownloadTask(QThread):
    """单个文件的后台下载任务。"""

    progress = Signal(int, int, float)   # 已下载字节, 总字节, 速度 B/s
    finished_ok = Signal(str)            # 最终文件路径
    failed = Signal(str)

    def __init__(self, url: str, dest_dir: Path, filename: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self.url = url
        self.dest_dir = Path(dest_dir)
        self.filename = filename
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:  # noqa: D102
        try:
            self.dest_dir.mkdir(parents=True, exist_ok=True)
            name = self.filename or _filename_from_url(self.url, "image.bin")
            target = self.dest_dir / name
            part = target.with_suffix(target.suffix + ".part")

            # 断点续传：已有 .part 则从断点继续
            resume_from = part.stat().st_size if part.exists() else 0
            req = urllib.request.Request(self.url, headers={"User-Agent": UA})
            if resume_from:
                req.add_header("Range", f"bytes={resume_from}-")

            with urllib.request.urlopen(req, timeout=30) as resp:
                # 服务器不支持 Range 时重新下载
                if resume_from and resp.status != 206:
                    resume_from = 0
                total = int(resp.headers.get("Content-Length", 0)) + resume_from
                cd = resp.headers.get("Content-Disposition", "")
                m = re.search(r'filename="?([^";]+)"?', cd)
                if m and not self.filename:
                    name = _filename_from_url(m.group(1), name)
                    target = self.dest_dir / name
                    part = target.with_suffix(target.suffix + ".part")

                done = resume_from
                last_t, last_b = time.time(), done
                with open(part, "ab" if resume_from else "wb") as f:
                    while not self._stop:
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        now = time.time()
                        if now - last_t > 0.4:
                            speed = (done - last_b) / (now - last_t)
                            self.progress.emit(done, total, speed)
                            last_t, last_b = now, done

            if self._stop:
                self.failed.emit("已取消（已保留断点，可续传）")
                return
            if part.exists():
                if target.exists():
                    target.unlink()
                part.rename(target)
            self.progress.emit(target.stat().st_size, target.stat().st_size, 0.0)
            self.finished_ok.emit(str(target))
        except urllib.error.HTTPError as e:
            self.failed.emit(f"HTTP {e.code}: {e.reason}")
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
