"""后台任务：镜像准备（解压/格式转换），避免阻塞 UI。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .imageprep import prepare_image


class ImagePrepWorker(QThread):
    progress = Signal(int, int, str)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, image: str, workdir: Path, parent=None) -> None:
        super().__init__(parent)
        self.image = image
        self.workdir = Path(workdir)

    def run(self) -> None:  # noqa: D102
        try:
            out = prepare_image(self.image, self.workdir, self._emit)
            self.finished_ok.emit(str(out))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))

    def _emit(self, done: int, total: int, stage: str) -> None:
        self.progress.emit(done, total, stage)
