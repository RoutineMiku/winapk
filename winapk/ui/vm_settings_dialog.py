"""虚拟机设备设置：显卡模式、网络、音频、USB 透传、快照。"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
    QWidget,
)

from ..core.qemu import GPU_MODES, QemuBackend
from ..core.store import VMProfile


class VMSettingsDialog(QDialog):
    def __init__(self, vm: VMProfile, backend: QemuBackend, parent=None) -> None:
        super().__init__(parent)
        self.vm = vm
        self.backend = backend
        self.setWindowTitle(f"设备设置 - {vm.name}")
        self.setMinimumWidth(600)
        self._build()

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.sp_cpu = QSpinBox(); self.sp_cpu.setRange(1, 32); self.sp_cpu.setValue(self.vm.cpu_cores)
        form.addRow("CPU 核心数", self.sp_cpu)

        self.sp_ram = QSpinBox(); self.sp_ram.setRange(1024, 65536)
        self.sp_ram.setSingleStep(512); self.sp_ram.setValue(self.vm.ram_mb)
        form.addRow("内存 (MB)", self.sp_ram)

        # 显卡
        self.cb_gpu = QComboBox()
        for key, label in GPU_MODES.items():
            self.cb_gpu.addItem(label, key)
        idx = self.cb_gpu.findData(self.vm.gpu_mode)
        self.cb_gpu.setCurrentIndex(max(0, idx))
        form.addRow("显卡", self.cb_gpu)

        gpu_hint = QLabel(
            "virgl 3D 加速需要宿主 GPU 支持 OpenGL；Android-x86 若花屏可切换到“VGA 标准”。"
            + ("" if self.backend.has_virgl else "　（当前 QEMU 构建不支持 virtio-vga-gl）")
        )
        gpu_hint.setWordWrap(True)
        gpu_hint.setStyleSheet("color:#888;font-size:11px;")
        form.addRow("", gpu_hint)

        # 网络
        self.cb_net = QComboBox()
        self.cb_net.addItem("用户态 NAT（默认，可上网 + ADB 转发）", "user")
        self.cb_net.addItem("无网络", "none")
        self.cb_net.setCurrentIndex(max(0, self.cb_net.findData(self.vm.net_mode)))
        form.addRow("网络", self.cb_net)

        self.sp_port = QSpinBox(); self.sp_port.setRange(1024, 65535); self.sp_port.setValue(self.vm.adb_host_port)
        form.addRow("ADB 宿主端口", self.sp_port)

        # 音频
        self.ck_audio = QCheckBox("启用音频输出")
        self.ck_audio.setChecked(self.vm.audio)
        drv = self.backend.best_audio_driver()
        self.ck_audio.setText(f"启用音频输出（后端：{drv or '不可用'}）")
        self.ck_audio.setEnabled(drv is not None)
        form.addRow("", self.ck_audio)

        # 快照
        self.ck_snap = QCheckBox("临时模式：关机后丢弃所有改动（沙箱/试用）")
        self.ck_snap.setChecked(self.vm.snapshot)
        form.addRow("", self.ck_snap)

        lay.addLayout(form)

        # USB 透传
        lay.addWidget(QLabel("<b>USB 设备透传</b>（蓝牙适配器、U 盘、外设）"))
        usb_hint = QLabel(
            "填写设备的 VID:PID（十六进制，可在“设备管理器 → 属性 → 详细信息 → 硬件 Id”查看，形如 USB\\VID_0A12&PID_0001）。"
            "蓝牙在 QEMU 中无法模拟，只能透传实体蓝牙适配器（需 Windows 端先解除其驱动占用，成功率取决于设备）。"
            if self.backend.has_usb_host else
            "当前 QEMU 构建不支持 USB 透传。"
        )
        usb_hint.setWordWrap(True)
        usb_hint.setStyleSheet("color:#888;font-size:11px;")
        lay.addWidget(usb_hint)

        self.list_usb = QListWidget()
        for dev in self.vm.usb_passthrough:
            self.list_usb.addItem(f"{dev.get('name') or 'USB 设备'}　{dev.get('vendorid')}:{dev.get('productid')}")
        lay.addWidget(self.list_usb)

        row = QHBoxLayout()
        self.ed_vid = QLineEdit(); self.ed_vid.setPlaceholderText("VID 如 0a12")
        self.ed_pid = QLineEdit(); self.ed_pid.setPlaceholderText("PID 如 0001")
        btn_add = QPushButton("添加")
        btn_add.clicked.connect(self._add_usb)
        btn_del = QPushButton("移除选中")
        btn_del.clicked.connect(self._del_usb)
        for w in (self.ed_vid, self.ed_pid, btn_add, btn_del):
            row.addWidget(w)
        lay.addLayout(row)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add_usb(self) -> None:
        vid = self.ed_vid.text().strip().lower().replace("0x", "")
        pid = self.ed_pid.text().strip().lower().replace("0x", "")
        if not vid or not pid:
            QMessageBox.warning(self, "格式错误", "请填写 VID 和 PID（十六进制）")
            return
        self.vm.usb_passthrough.append({"vendorid": vid, "productid": pid, "name": ""})
        self.list_usb.addItem(f"USB 设备　{vid}:{pid}")
        self.ed_vid.clear(); self.ed_pid.clear()

    def _del_usb(self) -> None:
        row = self.list_usb.currentRow()
        if row < 0:
            return
        self.list_usb.takeItem(row)
        self.vm.usb_passthrough.pop(row)

    def _save(self) -> None:
        self.vm.cpu_cores = self.sp_cpu.value()
        self.vm.ram_mb = self.sp_ram.value()
        self.vm.gpu_mode = self.cb_gpu.currentData()
        self.vm.net_mode = self.cb_net.currentData()
        self.vm.adb_host_port = self.sp_port.value()
        self.vm.audio = self.ck_audio.isChecked()
        self.vm.snapshot = self.ck_snap.isChecked()
        self.accept()
