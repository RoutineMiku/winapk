"""引擎中心：并排展示四种虚拟化引擎的诊断、能力矩阵与修复入口。"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QTabWidget, QTextBrowser, QVBoxLayout,
    QWidget,
)

from ..core.backends import (
    ENGINE_HINTS, ENGINE_LABELS, ENGINE_ORDER, EngineRegistry, capabilities_text,
)
from .whpx_console import WhpxConsoleDialog, _script_path, run_elevated


class EngineCenterDialog(QDialog):
    """任意选择虚拟化引擎，并给出可执行的修复步骤。"""

    engine_selected = Signal(str)

    def __init__(self, registry: EngineRegistry, current: str = "whpx",
                 parent=None) -> None:
        super().__init__(parent)
        self.registry = registry
        self.current = current
        self.setWindowTitle("虚拟化引擎中心")
        self.resize(860, 640)

        lay = QVBoxLayout(self)
        head = QLabel(
            "四种引擎可随时切换；能力差异见各页签。"
            "「可用」表示当前环境能直接启动虚拟机。"
        )
        head.setWordWrap(True)
        lay.addWidget(head)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self._texts: dict[str, QTextBrowser] = {}
        self._status: dict[str, QLabel] = {}
        for eid in ENGINE_ORDER:
            tab = self._make_tab(eid)
            self.tabs.addTab(tab, ENGINE_LABELS[eid])
        idx = ENGINE_ORDER.index(current) if current in ENGINE_ORDER else 0
        self.tabs.setCurrentIndex(idx)

        row = QHBoxLayout()
        self.btn_choose = QPushButton("选择当前页签的引擎")
        self.btn_choose.clicked.connect(self._choose_current)
        row.addStretch(1)
        row.addWidget(self.btn_choose)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        lay.addLayout(row)

        self._refresh_all()

    # ---------------------------------------------------------------- 构建
    def _make_tab(self, eid: str):
        page = QVBoxLayout()
        tab = page
        eng = self.registry.get(eid)

        title = QLabel(f"<b>{ENGINE_LABELS[eid]}</b> — {eng.description}")
        title.setWordWrap(True)
        tab.addWidget(title)

        hint = QLabel(ENGINE_HINTS[eid])
        hint.setStyleSheet("color:#888;font-size:11px;")
        hint.setWordWrap(True)
        tab.addWidget(hint)

        status = QLabel("诊断中…")
        status.setWordWrap(True)
        status.setFont(QFont("Consolas", 10))
        self._status[eid] = status
        tab.addWidget(status)

        text = QTextBrowser()
        text.setOpenExternalLinks(True)
        text.setFont(QFont("Consolas", 9))
        self._texts[eid] = text
        tab.addWidget(text, 1)

        buttons = QHBoxLayout()
        recheck = QPushButton("重新诊断")
        recheck.clicked.connect(lambda: self._refresh_one(eid))
        buttons.addWidget(recheck)

        if eid == "whpx":
            b = QPushButton("一键启用虚拟化（管理员）")
            b.clicked.connect(self._enable_whpx)
            buttons.addWidget(b)
            b = QPushButton("打开 WHPX 控制台")
            b.clicked.connect(self._open_whpx_console)
            buttons.addWidget(b)
        elif eid == "qemu":
            b = QPushButton("打开 QEMU 目录")
            b.clicked.connect(self._open_qemu_dir)
            buttons.addWidget(b)
        elif eid == "vbox":
            b = QPushButton("下载 VirtualBox")
            b.clicked.connect(lambda: QDesktopServices.openUrl(
                QUrl("https://www.virtualbox.org/wiki/Downloads")))
            buttons.addWidget(b)
        elif eid == "hyperv":
            b = QPushButton("以管理员身份运行 WinApk")
            b.clicked.connect(self._restart_as_admin)
            buttons.addWidget(b)
            b = QPushButton("启用 Hyper-V（管理员）")
            b.clicked.connect(self._enable_hyperv)
            buttons.addWidget(b)
        buttons.addStretch(1)
        tab.addLayout(buttons)
        widget = QWidget()
        widget.setLayout(page)
        return widget

    # ---------------------------------------------------------------- 诊断
    def _refresh_all(self) -> None:
        for eid in ENGINE_ORDER:
            self._refresh_one(eid)

    def _refresh_one(self, eid: str) -> None:
        d = self.registry.get(eid).diagnose()
        color = "#2e7d32" if d.usable else ("#b26a00" if d.installed else "#9e9e9e")
        self._status[eid].setText(
            f"<span style='color:{color}'><b>● {d.state}</b></span>　{d.summary}"
        )
        lines = ["— 能力矩阵 —", capabilities_text(self.registry.capabilities(eid))]
        if d.hint:
            lines += ["", "— 如何修复 —", d.hint]
        if d.errors:
            lines += ["", "— 详细错误 —"] + [f"  · {e}" for e in d.errors]
        if eid == "qemu":
            q = self.registry.get(eid).impl  # type: ignore[attr-defined]
            lines += ["", "— 探测详情 —", f"  路径: {q.root or '系统 PATH'}",
                      f"  加速器: {', '.join(q.accelerators) or '无'}",
                      f"  音频: {', '.join(q.audio_drivers) or '无'}"]
        if eid == "whpx":
            lines += ["", "— 提示 —",
                      "自研内核可引导 bzImage 并在控制台输出串口日志；"
                      "Android 引导链仍在开发中。"]
        self._texts[eid].setPlainText("\n".join(lines))

    # ---------------------------------------------------------------- 动作
    def _current_engine(self) -> str:
        return ENGINE_ORDER[self.tabs.currentIndex()]

    def _choose_current(self) -> None:
        eid = self._current_engine()
        d = self.registry.get(eid).diagnose()
        if not d.usable:
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Question)
            box.setWindowTitle("引擎尚未就绪")
            box.setText(f"{ENGINE_LABELS[eid]} 当前不可用：{d.summary}")
            box.setInformativeText(d.hint or "仍要切换到这个引擎吗？")
            b_yes = box.addButton("仍然切换", QMessageBox.AcceptRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is not b_yes:
                return
        self.engine_selected.emit(eid)
        self.current = eid
        self.accept()

    def _enable_whpx(self) -> None:
        script = _script_path("enable-whpx.cmd")
        if script is None or not run_elevated(script):
            self._texts["whpx"].appendPlainText(
                "\n未能拉起提权脚本。请手动右键 tools/enable-whpx.cmd → 以管理员身份运行。")
            return
        self._texts["whpx"].appendPlainText(
            "\n已发起管理员任务；执行完成后请重启电脑，再点「重新诊断」。")

    def _enable_hyperv(self) -> None:
        script = _script_path("enable-hyperv.cmd")
        if script is None or not run_elevated(script):
            self._texts["hyperv"].appendPlainText(
                "\n未能拉起提权脚本。请手动右键 tools/enable-hyperv.cmd → 以管理员身份运行。")
            return
        self._texts["hyperv"].appendPlainText(
            "\n已发起管理员任务；执行完成后请重启电脑，并以管理员身份运行 WinApk。")

    def _open_whpx_console(self) -> None:
        WhpxConsoleDialog(2048, self).exec()
        self._refresh_one("whpx")

    def _open_qemu_dir(self) -> None:
        from ..core.qemu import BUNDLED_QEMU_DIR
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(BUNDLED_QEMU_DIR)))

    def _restart_as_admin(self) -> None:
        target = Path(sys.argv[0]).resolve()
        if target.suffix.lower() != ".exe":
            target = Path(sys.executable)
        try:
            r = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", str(target), None, None, 1
            )
            if int(r) <= 32:
                self._texts["hyperv"].appendPlainText("\n未能提权，请右键 WinApk.exe 手动运行。")
        except Exception as e:  # noqa: BLE001
            self._texts["hyperv"].appendPlainText(f"\n提权失败：{e}")
