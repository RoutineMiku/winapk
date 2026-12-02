"""WHPX 虚拟机控制台窗口：环境诊断、一键启用、内核引导与串口输出。"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)

from ..core.whpx import WhpxPartition, diagnose
from ..core.whpx import linuxboot
from ..core.whpx.selftest import _build_guest

BANNER = (
    "WHPX 控制台\n"
    "自研虚拟化内核的串口输出窗口（不依赖 QEMU / VirtualBox）。\n"
    "  · 「客户机通路测试」：16 位实模式客户机，验证 hypervisor 通路\n"
    "  · 「引导 Linux 内核」：按 Linux 64 位引导协议装载 bzImage\n"
)

TEST_GUEST_MSG = b"WHPX hypervisor OK. QEMU-free path is alive.\n"


def _script_path(name: str) -> Path | None:
    """定位随程序分发的 tools 脚本。"""
    candidates = []
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidates.append(Path(base) / "tools" / name)
    here = Path(__file__).resolve()
    candidates.append(here.parents[2] / "tools" / name)   # <repo>/tools
    candidates.append(here.parents[3] / "tools" / name)
    candidates.append(Path.cwd() / "tools" / name)
    for c in candidates:
        if c.exists():
            return c
    return None


def run_elevated(script: Path) -> bool:
    """以管理员身份运行脚本，返回是否成功发起（会弹出 UAC）。"""
    try:
        r = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "cmd.exe", f'/c "{script}"', None, 1
        )
        return int(r) > 32
    except Exception:
        return False


class _VmThread(QThread):
    """在后台线程里跑客户机，串口输出通过信号回传。"""

    output = Signal(str)
    failed = Signal(str)
    stopped = Signal()
    info = Signal(str)

    def __init__(self, ram_mb: int = 16, kernel: bytes | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.ram_mb = ram_mb
        self.kernel = kernel
        self._stop = False
        self._vm: WhpxPartition | None = None

    def stop(self) -> None:
        self._stop = True
        if self._vm is not None:
            self._vm.cancel()

    def run(self) -> None:  # noqa: D102
        vm = WhpxPartition(ram_mb=self.ram_mb, log=lambda s: self.info.emit(s))
        self._vm = vm
        try:
            vm.create(cpu_count=1)
            vm.map_ram()
            vm.add_vcpu(0)
            vm.io.on_console(lambda s: self.output.emit(s))

            if self.kernel is None:
                vm.write_mem(0x1000, _build_guest(TEST_GUEST_MSG))
                vm.setup_real_mode(0x1000)
                vm.run(max_exits=200_000, stop=lambda: self._stop)
            else:
                layout = vm.boot_linux(self.kernel)
                hdr = layout.header
                self.info.emit(
                    f"[boot] 内核协议 {hdr.version_str}，"
                    f"装载 0x{layout.load_addr:X}，入口 0x{layout.entry:X}"
                )
                self.info.emit("[boot] 若内核已配置 console=ttyS0，下方即为内核日志")
                vm.run(max_exits=5_000_000, stop=lambda: self._stop)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
        finally:
            vm.close()
            self.stopped.emit()


class WhpxConsoleDialog(QDialog):
    """WHPX 自研引擎的诊断与运行面板。"""

    def __init__(self, ram_mb: int = 1024, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("WHPX 自研虚拟机控制台")
        self.resize(820, 600)
        self._thread: _VmThread | None = None
        self._kernel_path: str = ""
        self._diag = None

        lay = QVBoxLayout(self)
        self.lb_status = QLabel("检查 WHPX 可用性…")
        self.lb_status.setWordWrap(True)
        lay.addWidget(self.lb_status)

        # 内核选择行
        krow = QHBoxLayout()
        krow.addWidget(QLabel("内核镜像"))
        self.ed_kernel = QLineEdit()
        self.ed_kernel.setPlaceholderText("选择一个 bzImage / vmlinuz（可留空做通路测试）")
        self.btn_browse = QPushButton("浏览…")
        krow.addWidget(self.ed_kernel, 1)
        krow.addWidget(self.btn_browse)
        lay.addLayout(krow)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setFont(QFont("Consolas", 10))
        lay.addWidget(self.console, 1)

        row = QHBoxLayout()
        self.btn_check = QPushButton("重新自检")
        self.btn_test = QPushButton("客户机通路测试")
        self.btn_boot = QPushButton("引导 Linux 内核")
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setEnabled(False)
        row.addWidget(self.btn_check)
        row.addWidget(self.btn_test)
        row.addWidget(self.btn_boot)
        row.addWidget(self.btn_stop)
        row.addStretch(1)
        lay.addLayout(row)

        row2 = QHBoxLayout()
        self.btn_enable = QPushButton("一键启用虚拟化（管理员）")
        self.btn_features = QPushButton("打开 Windows 功能")
        row2.addWidget(self.btn_enable)
        row2.addStretch(1)
        row2.addWidget(self.btn_features)
        lay.addLayout(row2)

        self.btn_check.clicked.connect(self._run_diagnose)
        self.btn_test.clicked.connect(lambda: self._start(None))
        self.btn_boot.clicked.connect(self._boot)
        self.btn_stop.clicked.connect(self._stop)
        self.btn_features.clicked.connect(self._open_features)
        self.btn_enable.clicked.connect(self._enable)
        self.btn_browse.clicked.connect(self._browse)

        self._run_diagnose()

    # ---------------------------------------------------------------- 诊断
    def _run_diagnose(self) -> None:
        self.console.clear()
        self.console.appendPlainText(BANNER)
        self.console.appendPlainText("— 环境诊断 —")
        d = diagnose()
        self._diag = d
        self.console.appendPlainText(f"WinHvPlatform.dll : {'已加载' if d.dll_loaded else '缺失'}")
        self.console.appendPlainText(f"Hypervisor 运行中 : {d.hypervisor_present}")
        self.console.appendPlainText(f"能力位            : 0x{d.features:016X}")
        self.console.appendPlainText(f"ProcessorCount 可设: {d.processor_count_settable}")
        self.console.appendPlainText(f"分区 setup        : {d.setup_ok}")
        self.console.appendPlainText(f"结论              : {d.summary()}")
        for e in d.errors:
            self.console.appendPlainText(f"  · {e}")
        self.console.appendPlainText("")
        self.lb_status.setText(d.summary())
        self.btn_test.setEnabled(d.usable)
        self.btn_boot.setEnabled(d.usable)
        self.btn_enable.setEnabled(not d.usable)

    # ---------------------------------------------------------------- 动作
    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 Linux 内核镜像", "",
            "内核镜像 (*.img *.iso *.bin vmlinuz* bzImage*);;所有文件 (*.*)"
        )
        if path:
            self._kernel_path = path
            self.ed_kernel.setText(path)

    def _boot(self) -> None:
        path = self.ed_kernel.text().strip()
        if not path:
            QMessageBox.information(self, "未选择内核", "请先选择 bzImage 内核镜像。")
            return
        try:
            data = Path(path).read_bytes()
            hdr = linuxboot.parse_header(data)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "不是可引导内核",
                                f"{path}\n\n{e}\n\n"
                                "提示：需要 Linux bzImage（含 0xAA55 与 HdrS 头），"
                                "ISO 请先解出其中的 vmlinuz。")
            return
        if not hdr.supports_64bit:
            QMessageBox.warning(self, "不支持 64 位入口",
                                "该内核未声明 XLF_KERNEL_64，当前内核仅支持 64 位入口引导。")
            return
        self.console.appendPlainText(
            f"\n[boot] 协议 {hdr.version_str}，pref=0x{hdr.pref_address:X}，"
            f"init_size={hdr.init_size // 1024 // 1024} MB\n"
        )
        self._start(data)

    def _start(self, kernel: bytes | None) -> None:
        self.btn_test.setEnabled(False)
        self.btn_boot.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.lb_status.setText("客户机运行中…")
        ram = max(16, 1024 if kernel else 16)
        t = _VmThread(ram, kernel, self)
        t.output.connect(self.console.insertPlainText)
        t.info.connect(lambda s: self.console.appendPlainText(s))
        t.failed.connect(self._on_failed)
        t.stopped.connect(self._on_stopped)
        self._thread = t
        t.start()

    def _stop(self) -> None:
        if self._thread is not None:
            self._thread.stop()
            self.lb_status.setText("正在停止…")

    def _on_failed(self, msg: str) -> None:
        self.console.appendPlainText(f"\n[失败] {msg}\n")

    def _on_stopped(self) -> None:
        self.btn_stop.setEnabled(False)
        ok = bool(self._diag and self._diag.usable)
        self.btn_test.setEnabled(ok)
        self.btn_boot.setEnabled(ok)
        self.lb_status.setText("客户机已停止")

    def _open_features(self) -> None:
        try:
            ctypes.windll.shell32.ShellExecuteW(
                None, "open", "optionalfeatures.exe", None, None, 1
            )
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "无法打开", str(e))

    def _enable(self) -> None:
        script = _script_path("enable-whpx.cmd")
        if script is None:
            QMessageBox.warning(
                self, "找不到脚本",
                "未找到 tools/enable-whpx.cmd。\n\n"
                "可手动以管理员身份执行：\n"
                "dism /online /enable-feature /featurename:HypervisorPlatform /all",
            )
            return
        if not run_elevated(script):
            QMessageBox.information(
                self, "已取消",
                "未获得管理员授权。可手动右键 tools/enable-whpx.cmd → 以管理员身份运行。",
            )
            return
        self.console.appendPlainText(
            "\n[启用] 已发起管理员任务：启用 HypervisorPlatform + VirtualMachinePlatform。\n"
            "[启用] 脚本执行完成后请【重启电脑】，再回到这里点「重新自检」。\n"
        )
        self.lb_status.setText("等待授权/执行后重启电脑")

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._thread is not None and self._thread.isRunning():
            self._thread.stop()
            self._thread.wait(3000)
        super().closeEvent(event)
