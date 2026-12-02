"""镜像市场：可启动镜像下载、真机固件入口、自定义链接下载。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
    QPushButton, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from ..core.downloader import DownloadTask
from ..core.roms import BOOTABLE_SOURCES, FIRMWARE_SOURCES, RomEntry
from ..core.store import data_dir


class RomStoreDialog(QDialog):
    """镜像市场。下载完成后通过 rom_ready 通知主窗口直接创建虚拟机。"""

    rom_ready = Signal(str, str)  # 镜像路径, 建议虚拟机名

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("镜像市场")
        self.resize(880, 560)
        self._task: DownloadTask | None = None
        self._current: RomEntry | None = None
        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._tab_bootable(), "可启动镜像")
        tabs.addTab(self._tab_firmware(), "真机固件（RomCloud）")
        tabs.addTab(self._tab_custom(), "自定义链接")
        root.addWidget(tabs, 1)

        # 底部：进度条 + 操作
        bar = QHBoxLayout()
        self.pb = QProgressBar()
        self.pb.setVisible(False)
        self.lb_status = QLabel("")
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel)
        bar.addWidget(self.lb_status, 1)
        bar.addWidget(self.pb, 2)
        bar.addWidget(self.btn_cancel)
        root.addLayout(bar)

    def _tab_bootable(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel(
            "以下镜像可以直接在 QEMU 虚拟机中引导，装好系统后即可通过 ADB 安装任意 APK。"
        ))

        body = QHBoxLayout()
        self.list_roms = QListWidget()
        self.list_roms.currentRowChanged.connect(self._on_pick)
        body.addWidget(self.list_roms, 1)

        right = QVBoxLayout()
        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(True)
        right.addWidget(self.detail, 1)
        self.btn_download = QPushButton("下载并创建虚拟机")
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self._download_bootable)
        right.addWidget(self.btn_download)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)

        for src in BOOTABLE_SOURCES:
            for e in src.entries:
                item = QListWidgetItem(f"{e.name}　[{e.android}]　~{e.size_mb} MB")
                item.setData(Qt.UserRole, e)
                self.list_roms.addItem(item)
        return w

    def _tab_firmware(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        warn = QLabel(
            "⚠ RomCloud 收录的是各品牌<b>官方 ROM 固件</b>（线刷包/卡刷包），"
            "与具体机型的 SoC、设备树和 bootloader 签名绑定，"
            "<b>只能在对应型号真机上刷入，无法在 QEMU 虚拟机中启动</b>。<br>"
            "这里提供浏览器入口用于真机刷机；虚拟机请使用左侧“可启动镜像”。"
        )
        warn.setWordWrap(True)
        warn.setStyleSheet("background:#fff7e6;border:1px solid #ffd591;padding:10px;border-radius:6px;")
        lay.addWidget(warn)

        src = FIRMWARE_SOURCES[0]
        lay.addWidget(QLabel(f"来源：{src.name}　{src.homepage}"))
        grid = QGridLayout()
        for i, (name, url) in enumerate(src.brand_links):
            btn = QPushButton(name)
            btn.setToolTip(url)
            btn.setMinimumHeight(36)
            btn.clicked.connect(lambda _=False, u=url: QDesktopServices.openUrl(u))
            grid.addWidget(btn, i // 5, i % 5)
        lay.addLayout(grid)
        lay.addWidget(QLabel("点击品牌按钮会在系统浏览器中打开对应品牌页面，选择合适的机型与固件下载。"))
        lay.addStretch(1)
        return w

    def _tab_custom(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel(
            "粘贴任意可直链下载的镜像地址（.iso / .img / .img.xz / .zip）。"
            "例如从 RomCloud 机型页复制到的下载链接，或自建的 GSI 镜像。"
        ))
        row = QHBoxLayout()
        self.ed_url = QLineEdit()
        self.ed_url.setPlaceholderText("https://example.com/rom.img.xz")
        row.addWidget(self.ed_url, 1)
        self.btn_custom = QPushButton("下载")
        self.btn_custom.clicked.connect(self._download_custom)
        row.addWidget(self.btn_custom)
        lay.addLayout(row)
        lay.addWidget(QLabel(
            "下载完成后会询问是否立即创建虚拟机。"
            "注意：真机固件即使下载下来也无法在虚拟机启动，请确认是 ISO 或可引导 img。"
        ))
        lay.addStretch(1)
        return w

    # ------------------------------------------------------------------ 逻辑
    def _on_pick(self, _row: int) -> None:
        item = self.list_roms.currentItem()
        if item is None:
            return
        e: RomEntry = item.data(Qt.UserRole)
        self._current = e
        self.btn_download.setEnabled(True)
        self.detail.setHtml(
            f"<h3>{e.name}</h3>"
            f"<p><b>安卓版本：</b>{e.android}　<b>架构：</b>{e.arch}　"
            f"<b>大小：</b>约 {e.size_mb} MB</p>"
            f"<p>{e.notes}</p>"
            f"<p style='color:#888'>标签：{', '.join(e.tags) or '无'}</p>"
            f"<p><b>下载地址：</b><br><span style='color:#3b82f6'>{e.url}</span></p>"
        )

    def _start_download(self, url: str, name: str | None = None) -> None:
        if self._task is not None and self._task.isRunning():
            QMessageBox.information(self, "提示", "已有下载任务在进行")
            return
        dest = data_dir() / "roms"
        self._task = DownloadTask(url, dest, name, self)
        self._task.progress.connect(self._on_progress)
        self._task.finished_ok.connect(lambda p: self._on_done(Path(p)))
        self._task.failed.connect(self._on_failed)
        self.pb.setVisible(True)
        self.pb.setRange(0, 100)
        self.pb.setValue(0)
        self.btn_cancel.setVisible(True)
        self.lb_status.setText("正在连接…")
        self.btn_download.setEnabled(False)
        self.btn_custom.setEnabled(False)
        self._task.start()

    def _download_bootable(self) -> None:
        if self._current is None:
            return
        name = self._current.name.replace(" ", "-").replace("(", "").replace(")", "") + ".iso"
        self._start_download(self._current.url, name)

    def _download_custom(self) -> None:
        url = self.ed_url.text().strip()
        if not url.lower().startswith(("http://", "https://")):
            QMessageBox.warning(self, "地址无效", "请输入 http(s) 开头的下载直链")
            return
        self._start_download(url)

    def _on_progress(self, done: int, total: int, speed: float) -> None:
        if total > 0:
            self.pb.setValue(int(done * 100 / total))
        mb = done / 1024 / 1024
        total_mb = total / 1024 / 1024 if total else 0
        self.lb_status.setText(
            f"{mb:.0f} / {total_mb:.0f} MB　{speed / 1024 / 1024:.1f} MB/s"
        )

    def _on_done(self, path: Path) -> None:
        self.pb.setValue(100)
        self.btn_cancel.setVisible(False)
        self.btn_download.setEnabled(True)
        self.btn_custom.setEnabled(True)
        self.lb_status.setText(f"下载完成：{path.name}（{path.stat().st_size / 1024 / 1024:.0f} MB）")
        if QMessageBox.question(
            self, "下载完成",
            f"{path.name} 已下载完成。\n是否立即创建虚拟机并启动？"
        ) == QMessageBox.Yes:
            self.rom_ready.emit(str(path), path.stem)
            self.accept()

    def _on_failed(self, msg: str) -> None:
        self.pb.setVisible(False)
        self.btn_cancel.setVisible(False)
        self.btn_download.setEnabled(True)
        self.btn_custom.setEnabled(True)
        self.lb_status.setText("下载失败")
        QMessageBox.critical(self, "下载失败", msg)

    def _cancel(self) -> None:
        if self._task is not None:
            self._task.stop()
            self.lb_status.setText("正在取消…")

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._task is not None and self._task.isRunning():
            self._task.stop()
            self._task.wait(2000)
        super().closeEvent(event)
