"""最小设备模型：16550 串口（控制台）+ IO 端口空间分发。"""

from __future__ import annotations

from typing import Callable


class SerialUart:
    """COM1 兼容的 16550 UART，输出重定向到回调（控制台窗口/日志）。"""

    BASE = 0x3F8
    SIZE = 8

    def __init__(self, on_output: Callable[[str], None] | None = None) -> None:
        self.on_output = on_output or (lambda s: None)
        self._lcr = 0x03       # 8N1
        self._dlab = False
        self._fifo = 0xC1
        self._mcr = 0x0B

    def in_range(self, port: int, size: int = 1) -> bool:
        return self.BASE <= port and port + size <= self.BASE + self.SIZE

    def write(self, port: int, size: int, value: int) -> None:
        reg = port - self.BASE
        if reg == 0:
            if self._dlab:
                return  # DLL 写入，忽略波特率
            data = value.to_bytes(max(size, 1), "little")
            self.on_output(data.decode("latin-1", "replace"))
        elif reg == 1:
            if self._dlab:
                return  # DLM
            return  # IER：未实现中断
        elif reg == 2:
            self._fifo = value
        elif reg == 3:
            self._lcr = value
            self._dlab = bool(value & 0x80)
        elif reg == 4:
            self._mcr = value

    def read(self, port: int, size: int = 1) -> int:
        reg = port - self.BASE
        if reg == 2:      # IIR：无挂起中断
            return 0x01
        if reg == 5:      # LSR：THR 空 + TEMT，可发送
            return 0x60
        if reg == 6:      # MSR
            return 0xB0
        if reg in (0, 1) and self._dlab:
            return 0x01   # 伪波特率除数
        return 0x00


class IoPortSpace:
    """IO 端口空间：注册设备后分发读写。"""

    def __init__(self) -> None:
        self._writers: list[tuple[int, int, Callable[[int, int, int], None]]] = []
        self._readers: list[tuple[int, int, Callable[[int, int], int]]] = []
        self.unhandled_write: list[int] = []
        self.unhandled_read: list[int] = []
        self.uart = SerialUart()
        self.add_device(self.uart.BASE, self.uart.SIZE,
                        self.uart.write, self.uart.read)

    def add_device(self, base: int, size: int, writer, reader) -> None:
        self._writers.append((base, base + size, writer))
        self._readers.append((base, base + size, reader))

    def write(self, port: int, size: int, value: int) -> bool:
        for lo, hi, fn in self._writers:
            if lo <= port < hi:
                fn(port, size, value)
                return True
        if len(self.unhandled_write) < 64:
            self.unhandled_write.append(port)
        return False

    def read(self, port: int, size: int) -> int:
        for lo, hi, fn in self._readers:
            if lo <= port < hi:
                return fn(port, size)
        if len(self.unhandled_read) < 64:
            self.unhandled_read.append(port)
        return 0xFF

    def on_console(self, cb: Callable[[str], None]) -> None:
        self.uart.on_output = cb
