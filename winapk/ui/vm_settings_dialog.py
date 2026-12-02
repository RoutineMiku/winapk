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
    def __init__(self, vm: VMProfile, backend: QemuBackend | None, parent=None,
                 caps: dict | None = None, engine_label: str = "") -> None:
        super().__init__(parent)
        self.vm = vm
        self.backend = backend
        self.caps = caps or {}
        self.engine_label = engine_label
        self.setWindowTitle(f"设备设置 - {vm.name}"
                            + (f"（{engine_label}）" if engine_label else ""))
        self.setMinimumWidth(600)
        self._build()

    def _cap(self, key: str, fallback: bool = True) -> bool:
        cap = self.caps.get(key)
        return cap.supported if cap is not None else fallback

    def _cap_note(self, key: str) -> str:
        cap = self.caps.get(key)
        return cap.note if cap is not None and cap.note else ""

    def _build(self) -> None:
        lay = QVBoxLayout(self)
        if self.engine_label:
            unsupported = [
                label for key, label in (
                    ("gpu_3d", "3D 显卡"), ("usb", "USB 透传"),
                    ("bluetooth", "蓝牙"), ("audio", "音频"),
                    ("snapshot", "快照"), ("aarch64", "ARM64"),
                )
                if not self._cap(key)
            ]
            info = QLabel(
                f"当前引擎：<b>{self.engine_label}</b>"
                + (f"　｜　不支持：{'、'.join(unsupported)}" if unsupported else "")
            )
            info.setWordWrap(True)
            lay.addWidget(info)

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

        has_3d = self._cap("gpu_3d", bool(getattr(self.backend, "has_virgl", False)))
        gpu_hint = QLabel(
            "virgl 3D 加速需要宿主 GPU 支持 OpenGL；Android-x86 若花屏可切换到“VGA 标准”。"
            + ("" if has_3d else "　（当前引擎不支持 3D 加速，将使用基础 VGA）")
            + (f"　{self._cap_note('gpu_3d')}" if self._cap_note("gpu_3d") else "")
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
        drv = None
        if self.backend is not None and hasattr(self.backend, "best_audio_driver"):
            drv = self.backend.best_audio_driver()
        audio_ok = self._cap("audio", drv is not None)
        self.ck_audio.setText(
            f"启用音频输出（{self._cap_note('audio') or drv or '当前引擎不支持'}）"
        )
        self.ck_audio.setEnabled(audio_ok)
        self.ck_audio.setChecked(self.vm.audio and audio_ok)
        form.addRow("", self.ck_audio)

        # 快照
        self.ck_snap = QCheckBox("临时模式：关机后丢弃所有改动（沙箱/试用）")
        self.ck_snap.setChecked(self.vm.snapshot)
        form.addRow("", self.ck_snap)

        lay.addLayout(form)

        # USB 透传
        lay.addWidget(QLabel("<b>USB 设备透传</b>（蓝牙适配器、U 盘、外设）"))
        usb_ok = self._cap("usb", bool(getattr(self.backend, "has_usb_host", False)))
        usb_hint = QLabel(
            "填写设备的 VID:PID（十六进制，可在“设备管理器 → 属性 → 详细信息 → 硬件 Id”查看，形如 USB\\VID_0A12&PID_0001）。"
            "蓝牙无法模拟，只能透传实体蓝牙适配器（需 Windows 端先解除其驱动占用）。"
            if usb_ok else
            ("当前引擎不支持 USB 透传。" + self._cap_note("usb"))
        )
        usb_hint.setWordWrap(True)
        usb_hint.setStyleSheet("color:#888;font-size:11px;")
        lay.addWidget(usb_hint)

        self.list_usb = QListWidget()
        self.list_usb.setEnabled(usb_ok)
        for dev in self.vm.usb_passthrough:
            self.list_usb.addItem(f"{dev.get('name') or 'USB 设备'}　{dev.get('vendorid')}:{dev.get('productid')}")
        lay.addWidget(self.list_usb)

        row = QHBoxLayout()
        self.ed_vid = QLineEdit(); self.ed_vid.setPlaceholderText("VID 如 0a12")
        self.ed_pid = QLineEdit(); self.ed_pid.setPlaceholderText("PID 如 0001")
        btn_add = QPushButton("添加")
        btn_add.setEnabled(usb_ok)
        btn_add.clicked.connect(self._add_usb)
        btn_del = QPushButton("移除选中")
        btn_del.setEnabled(usb_ok)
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
