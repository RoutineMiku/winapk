"""主窗口：虚拟机列表 + 详情 + 日志面板 + 镜像市场/设备设置/APK 安装。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QSplitter, QTextBrowser, QVBoxLayout, QWidget,
)

from .. import __app_name__, __version__
from ..core import adb
from ..core.backends import ENGINE_LABELS, EngineRegistry
from ..core.imageprep import inspect
from ..core.images import create_data_disk
from ..core.machine import RuntimeManager, VMRuntime
from ..core.qemu import QemuBackend, build_command, detect_backend
from ..core.settings import SettingsStore
from ..core.store import ProfileStore, VMProfile, data_dir
from ..core.whpx import diagnose as whpx_diagnose
from ..core.workers import ImagePrepWorker
from .create_vm_dialog import CreateVMDialog
from .engine_center import EngineCenterDialog
from .rom_store_dialog import RomStoreDialog
from .vm_settings_dialog import VMSettingsDialog
from .whpx_console import WhpxConsoleDialog


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{__app_name__} - 安卓虚拟机管理器 v{__version__}")
        self.resize(1040, 680)

        self.store = ProfileStore()
        self.app_settings = SettingsStore()
        self.backend: QemuBackend = detect_backend()
        self.engines = EngineRegistry.create(self.backend)
        self.runtimes = RuntimeManager(self)
        self.runtimes.log_line.connect(self._on_runtime_log)
        self.runtimes.state_changed.connect(self._on_runtime_state)
        self._prep_worker: ImagePrepWorker | None = None

        self._build_ui()
        self._refresh_vm_list()
        self._refresh_status()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget(self)
        root = QVBoxLayout(central)

        # 顶部工具栏
        top = QHBoxLayout()
        self.btn_store = QPushButton("镜像市场")
        self.btn_new = QPushButton("新建虚拟机")
        self.btn_start = QPushButton("启动")
        self.btn_stop = QPushButton("关机")
        self.btn_settings = QPushButton("设备设置")
        self.btn_apk = QPushButton("安装 APK")
        self.btn_delete = QPushButton("删除")
        for b in (self.btn_store, self.btn_new, self.btn_start, self.btn_stop,
                  self.btn_settings, self.btn_apk, self.btn_delete):
            top.addWidget(b)
        top.addSpacing(12)
        top.addWidget(QLabel("虚拟化引擎"))
        self.cb_engine = QComboBox()
        descriptions = {
            "whpx": "WHPX 自研内核（无第三方依赖）",
            "qemu": "QEMU（兼容性最好）",
            "vbox": "VirtualBox（USB / 快照完善）",
            "hyperv": "Hyper-V（原生高性能）",
        }
        for eid in ("whpx", "qemu", "vbox", "hyperv"):
            self.cb_engine.addItem(descriptions[eid], eid)
        idx = self.cb_engine.findData(self.app_settings.settings.backend)
        self.cb_engine.setCurrentIndex(max(0, idx))
        self.cb_engine.currentIndexChanged.connect(self._on_engine_changed)
        top.addWidget(self.cb_engine)
        self.btn_engine_check = QPushButton("引擎自检")
        self.btn_engine_check.clicked.connect(self._on_engine_check)
        top.addWidget(self.btn_engine_check)
        top.addStretch(1)
        self.top_progress = QProgressBar()
        self.top_progress.setMaximumWidth(220)
        self.top_progress.setVisible(False)
        top.addWidget(self.top_progress)
        root.addLayout(top)

        # 左：列表 / 右：详情 + 日志
        self.vm_list = QListWidget()
        self.vm_list.currentRowChanged.connect(self._on_select_vm)

        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(False)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Consolas", 9))
        self.log_view.setPlaceholderText("虚拟机运行日志将显示在这里…")

        right = QSplitter(Qt.Vertical)
        right.addWidget(self.detail)
        right.addWidget(self.log_view)
        right.setSizes([300, 300])

        left_box = QWidget()
        lv = QVBoxLayout(left_box)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("我的虚拟机"))
        lv.addWidget(self.vm_list, 1)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left_box)
        split.addWidget(right)
        split.setSizes([300, 740])
        root.addWidget(split, 1)
        self.setCentralWidget(central)

        # 信号
        self.btn_store.clicked.connect(self._open_store)
        self.btn_new.clicked.connect(self._on_create_vm)
        self.btn_start.clicked.connect(self._on_start_vm)
        self.btn_stop.clicked.connect(self._on_stop_vm)
        self.btn_settings.clicked.connect(self._on_settings)
        self.btn_apk.clicked.connect(self._on_install_apk)
        self.btn_delete.clicked.connect(self._on_delete_vm)

    def _refresh_status(self) -> None:
        adb_path = adb.find_adb()
        adb_txt = "已就绪" if adb_path else "未安装（安装 APK 时会提示下载）"
        eid = self.app_settings.settings.backend
        try:
            d = self.engines.get(eid).diagnose()
            engine_txt = f"{ENGINE_LABELS.get(eid, eid)}: {d.summary}"
            if d.hint:
                engine_txt += f"　|　{d.hint}"
        except Exception as e:  # noqa: BLE001
            engine_txt = f"引擎诊断失败（{e}）"
        self.statusBar().showMessage(f"{engine_txt}　|　ADB: {adb_txt}", 0)

    def _on_engine_changed(self, _idx: int) -> None:
        self.app_settings.settings.backend = self.cb_engine.currentData()
        self.app_settings.save()
        self._refresh_status()

    def _on_engine_check(self) -> None:
        """打开引擎中心：四种引擎的诊断、能力与修复入口。"""
        dlg = EngineCenterDialog(
            self.engines, self.app_settings.settings.backend, self
        )
        dlg.engine_selected.connect(self._select_engine)
        dlg.exec()

    def _select_engine(self, eid: str) -> None:
        idx = self.cb_engine.findData(eid)
        if idx >= 0:
            # setCurrentIndex 会触发 _on_engine_changed
            self.cb_engine.setCurrentIndex(idx)
        else:
            self.app_settings.settings.backend = eid
            self.app_settings.save()
            self._refresh_status()

    # ------------------------------------------------------------- 列表逻辑
    def _refresh_vm_list(self) -> None:
        self.vm_list.clear()
        for vm in self.store.vms:
            running = self.runtimes.is_running(vm.id)
            item = QListWidgetItem(f"{'🟢 ' if running else '⚪ '}{vm.name}（{vm.arch}）")
            item.setData(Qt.UserRole, vm.id)
            self.vm_list.addItem(item)

    def _current_vm(self) -> VMProfile | None:
        row = self.vm_list.currentRow()
        if row < 0:
            return None
        vm_id = self.vm_list.item(row).data(Qt.UserRole)
        for vm in self.store.vms:
            if vm.id == vm_id:
                return vm
        return None

    def _on_select_vm(self, _row: int) -> None:
        vm = self._current_vm()
        if vm is None:
            self.detail.clear()
            return
        running = self.runtimes.is_running(vm.id)
        if vm.system_image and Path(vm.system_image).exists():
            info = inspect(vm.system_image)
            img_line = (
                f"{vm.system_image}<br><span style='color:#888'>{info.kind} · "
                f"{info.size_mb:.0f} MB · {info.note}</span>"
            )
        else:
            img_line = "（未导入）"
        usb = ", ".join(
            f"{d.get('vendorid')}:{d.get('productid')}" for d in vm.usb_passthrough
        ) or "无"
        gpu_label = {
            "auto": "自动（优先 3D 加速）", "std": "标准 VGA", "virtio": "virtio-gpu",
            "virtio-gl": "virtio-vga-gl（3D 加速）",
        }.get(vm.gpu_mode, vm.gpu_mode)
        self.detail.setHtml(
            f"<h2>{vm.name}</h2>"
            f"<table cellpadding='4'>"
            f"<tr><td><b>架构</b></td><td>{vm.arch}</td></tr>"
            f"<tr><td><b>CPU / 内存</b></td><td>{vm.cpu_cores} 核 / {vm.ram_mb} MB</td></tr>"
            f"<tr><td><b>显卡</b></td><td>{gpu_label}</td></tr>"
            f"<tr><td><b>网络</b></td><td>{'用户态 NAT' if vm.net_mode == 'user' else '无'}</td></tr>"
            f"<tr><td><b>音频</b></td><td>{'开启' if vm.audio else '关闭'}</td></tr>"
            f"<tr><td><b>USB 透传</b></td><td>{usb}</td></tr>"
            f"<tr><td><b>系统镜像</b></td><td>{img_line}</td></tr>"
            f"<tr><td><b>数据盘</b></td><td>{vm.data_disk or '（未创建）'}</td></tr>"
            f"<tr><td><b>ADB</b></td><td>127.0.0.1:{vm.adb_host_port} → 客户机 5555</td></tr>"
            f"<tr><td><b>状态</b></td><td>{'🟢 运行中' if running else '⚪ 已停止'}</td></tr>"
            f"</table>"
            f"<p>启动后点「安装 APK」即可装应用；命令行也可 "
            f"<code>adb connect 127.0.0.1:{vm.adb_host_port}</code>。</p>"
        )

    # ------------------------------------------------------------- 动作
    def _open_store(self) -> None:
        dlg = RomStoreDialog(self)
        dlg.rom_ready.connect(self._on_rom_ready)
        dlg.exec()

    def _on_rom_ready(self, path: str, name: str) -> None:
        vm = VMProfile(name=(name[:40] or "安卓虚拟机"), arch="x86_64", system_image=path)
        disk = data_dir() / "disks" / f"{vm.id}_data.qcow2"
        try:
            create_data_disk(self.backend.qemu_img, disk, vm.data_disk_gb)
            vm.data_disk = str(disk)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "数据盘创建失败", str(e))
        self.store.add(vm)
        self._refresh_vm_list()
        self.vm_list.setCurrentRow(len(self.store.vms) - 1)
        if QMessageBox.question(self, "创建完成", f"「{vm.name}」已创建，是否立即启动？") == QMessageBox.Yes:
            self._on_start_vm()

    def _on_create_vm(self) -> None:
        dlg = CreateVMDialog(self.backend, self)
        if dlg.exec() != QDialog.Accepted:
            return
        cfg = dlg.result_config()
        vm = VMProfile(
            name=cfg["name"], arch=cfg["arch"], cpu_cores=cfg["cpu_cores"],
            ram_mb=cfg["ram_mb"], system_image=cfg["system_image"],
            adb_host_port=cfg["adb_host_port"], gpu_mode=cfg.get("gpu_mode", "auto"),
        )
        if cfg["create_data_disk"]:
            disk = data_dir() / "disks" / f"{vm.id}_data.qcow2"
            try:
                create_data_disk(self.backend.qemu_img, disk, cfg["data_disk_gb"])
                vm.data_disk = str(disk)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "数据盘创建失败", str(e))
        self.store.add(vm)
        self._refresh_vm_list()
        self.vm_list.setCurrentRow(len(self.store.vms) - 1)

    def _on_settings(self) -> None:
        vm = self._current_vm()
        if vm is None:
            QMessageBox.information(self, "提示", "请先选择一台虚拟机")
            return
        if self.runtimes.is_running(vm.id):
            QMessageBox.warning(self, "无法修改", "请先关闭虚拟机再修改设备设置")
            return
        eid = self.app_settings.settings.backend
        caps = self.engines.capabilities(eid)
        if VMSettingsDialog(
            vm, self.backend, self, caps=caps, engine_label=ENGINE_LABELS.get(eid, eid)
        ).exec() == QDialog.Accepted:
            self.store.update(vm)
            self._on_select_vm(self.vm_list.currentRow())

    def _on_start_vm(self) -> None:
        vm = self._current_vm()
        if vm is None:
            QMessageBox.information(self, "提示", "请先选择或新建一台虚拟机")
            return
        if self.runtimes.is_running(vm.id):
            return

        eid = self.app_settings.settings.backend

        # 自研 WHPX 内核路径（不依赖 QEMU）
        if eid == "whpx":
            d = self.engines.get("whpx").diagnose()
            if not d.usable:
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Warning)
                box.setWindowTitle("WHPX 内核未就绪")
                box.setText(d.summary())
                box.setInformativeText(
                    "在引擎中心点「一键启用虚拟化（管理员）」，脚本执行完成后重启电脑即可。"
                )
                b_open = box.addButton("打开引擎中心", QMessageBox.AcceptRole)
                box.addButton("取消", QMessageBox.RejectRole)
                box.exec()
                if box.clickedButton() is b_open:
                    self._on_engine_check()
                return
            WhpxConsoleDialog(getattr(vm, "ram_mb", 0) or self.app_settings.settings.whpx_ram_mb, self).exec()
            return

        if eid != "qemu" and (not vm.system_image or not Path(vm.system_image).exists()):
            QMessageBox.warning(self, "缺少系统镜像",
                                "这台虚拟机还没有有效的系统镜像，请从「镜像市场」下载或手动指定。")
            return

        if not vm.system_image or not Path(vm.system_image).exists():
            QMessageBox.warning(self, "缺少系统镜像",
                                "这台虚拟机还没有有效的系统镜像，请从「镜像市场」下载或手动指定。")
            return

        info = inspect(vm.system_image)
        if info.kind in ("xz", "gz", "zip", "sparse"):
            self._prepare_and_start(vm)
            return
        self._launch(vm, vm.system_image)

    def _prepare_and_start(self, vm: VMProfile) -> None:
        self.top_progress.setVisible(True)
        self.top_progress.setRange(0, 0)  # 忙碌动画
        self.statusBar().showMessage("正在准备镜像（解压/格式转换）…")
        worker = ImagePrepWorker(vm.system_image, data_dir() / "prepared" / vm.id, self)
        worker.progress.connect(self._on_prep_progress)
        worker.finished_ok.connect(lambda p, vid=vm.id: self._on_prep_done(vid, p))
        worker.failed.connect(self._on_prep_failed)
        self._prep_worker = worker
        worker.start()

    def _on_prep_progress(self, done: int, total: int, stage: str) -> None:
        if total > 0:
            self.top_progress.setRange(0, 100)
            self.top_progress.setValue(int(done * 100 / total))
        self.statusBar().showMessage(f"镜像准备：{stage}")

    def _on_prep_done(self, vm_id: str, prepared: str) -> None:
        self.top_progress.setVisible(False)
        self.statusBar().showMessage("镜像准备完成，正在启动…", 5000)
        vm = next((v for v in self.store.vms if v.id == vm_id), None)
        if vm is not None:
            self._launch(vm, prepared)

    def _on_prep_failed(self, msg: str) -> None:
        self.top_progress.setVisible(False)
        self.statusBar().showMessage("镜像准备失败", 5000)
        QMessageBox.critical(self, "镜像准备失败", msg)

    def _start_external(self, vm: VMProfile, eid: str, prepared_image: str) -> None:
        """VirtualBox / Hyper-V：按启动计划执行 CLI 命令。"""
        d = self.engines.get(eid).diagnose()
        if not d.usable:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle(f"{ENGINE_LABELS.get(eid, eid)} 未就绪")
            box.setText(d.summary())
            box.setInformativeText(d.hint or "请先在引擎中心完成安装/启用。")
            b_open = box.addButton("打开引擎中心", QMessageBox.AcceptRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is b_open:
                self._on_engine_check()
            return
        try:
            profile = replace(vm, system_image=prepared_image or vm.system_image)
            plan = self.engines.build_plan(eid, profile)
            for note in plan.notes:
                self.log_view.appendPlainText(f"[winapk] 提示：{note}")
            for cmd in plan.steps:
                if cmd.description:
                    self.log_view.appendPlainText(f"[winapk] {cmd.description}")
            self.runtimes.start_plan(vm.id, plan)
            self._refresh_vm_list()
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "启动失败", str(e))

    def _launch(self, vm: VMProfile, prepared_image: str) -> None:
        eid = self.app_settings.settings.backend
        if eid in ("vbox", "hyperv"):
            self._start_external(vm, eid, prepared_image)
            return
        try:
            cfg = vm.to_launch()
            cfg.system_image = prepared_image
            qmp_port = VMRuntime._pick_port()
            cmd = build_command(self.backend, cfg, qmp_port=qmp_port)
            self.log_view.appendPlainText("[winapk] " + " ".join(cmd))
            self.runtimes.start(vm.id, vm.name, cmd)
            self._refresh_vm_list()
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "启动失败", str(e))

    def _on_stop_vm(self) -> None:
        vm = self._current_vm()
        if vm and self.runtimes.is_running(vm.id):
            self.runtimes.stop(vm.id)

    def _on_install_apk(self) -> None:
        vm = self._current_vm()
        if vm is None:
            QMessageBox.information(self, "提示", "请先选择一台虚拟机")
            return
        if adb.find_adb() is None:
            if QMessageBox.question(
                self, "需要 platform-tools",
                "未找到 adb。是否下载官方 platform-tools（约 12 MB）到本程序数据目录？",
            ) != QMessageBox.Yes:
                return
            try:
                p = adb.download_platform_tools(data_dir() / "platform-tools.zip")
                QMessageBox.information(self, "完成", f"adb 已就绪：{p}")
                self._refresh_status()
            except Exception as e:  # noqa: BLE001
                QMessageBox.critical(self, "下载失败", str(e))
                return

        ok, out = adb.connect(port=vm.adb_host_port)
        if not ok:
            QMessageBox.warning(
                self, "无法连接设备",
                f"ADB 连接 127.0.0.1:{vm.adb_host_port} 失败：\n{out}\n\n"
                "请确认虚拟机已启动并完成开机（系统内 ADB 默认开启）。",
            )
            return

        path, _ = QFileDialog.getOpenFileName(self, "选择 APK", "", "安卓应用 (*.apk)")
        if not path:
            return
        serial = f"127.0.0.1:{vm.adb_host_port}"
        good, msg = adb.install_apk(serial, path)
        if good:
            QMessageBox.information(self, "安装成功", f"{Path(path).name} 已安装到 {vm.name}")
        else:
            QMessageBox.warning(self, "安装失败", msg)

    def _on_delete_vm(self) -> None:
        vm = self._current_vm()
        if vm is None:
            return
        if self.runtimes.is_running(vm.id):
            QMessageBox.warning(self, "无法删除", "请先关闭正在运行的虚拟机。")
            return
        if QMessageBox.question(self, "删除虚拟机",
                                f"确定删除「{vm.name}」吗？（磁盘与镜像文件不会删除）") != QMessageBox.Yes:
            return
        self.store.remove(vm.id)
        self._refresh_vm_list()
        self.detail.clear()

    # ------------------------------------------------------------- 日志/状态
    def _on_runtime_log(self, vm_id: str, line: str) -> None:
        self.log_view.appendPlainText(line)

    def _on_runtime_state(self, vm_id: str, state: str) -> None:
        self._refresh_vm_list()
        if state == "running":
            vm = next((v for v in self.store.vms if v.id == vm_id), None)
            if vm is not None:
                self.statusBar().showMessage(
                    f"{vm.name} 已启动，ADB: 127.0.0.1:{vm.adb_host_port}（开机完成后可用）", 0
                )
        self._on_select_vm(self.vm_list.currentRow())

    def closeEvent(self, event) -> None:  # noqa: N802
        self.runtimes.stop_all()
        if self._prep_worker is not None and self._prep_worker.isRunning():
            self._prep_worker.terminate()
        super().closeEvent(event)
