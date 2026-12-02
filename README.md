# WinApk — Windows 安卓虚拟机（自研 WHPX 内核 + 可选 QEMU 后端）

> 仓库：https://github.com/RoutineMiku/winapk
>
> 在 Windows 上运行安卓系统：浏览/下载镜像、创建虚拟机、装 APK、调试 ADB。
> 默认引擎是**自研 WHPX 虚拟化内核**（直接用 Windows Hypervisor Platform API，不依赖 QEMU）。

---

## 1. 两条引擎路线

| 引擎 | 依赖 | 状态 | 说明 |
|---|---|---|---|
| **WHPX 自研内核**（默认） | 仅 Windows 自带 WHPX | 🚧 内核通路已跑通，安卓引导链开发中 | 通过 `WinHvPlatform.dll` 创建分区、映射内存、运行 vCPU，自带串口/IO 设备模型 |
| QEMU | 需安装 QEMU | ✅ 可用 | 成熟的临时方案，支持 virtio / virgl / USB 透传 |

启动前系统会检查引擎可用性；WHPX 不可用时给出**可执行的修复步骤**，而不是含糊报错。

## 2. 自研 WHPX 内核当前能力

已实现（`winapk/core/whpx/`）：

- **分区生命周期**：`WHvCreatePartition` → 属性配置 → `WHvSetupPartition` → 销毁
- **内存**：`VirtualAlloc` + `WHvMapGpaRange` 映射客户机物理内存，支持任意偏移读写
- **虚拟处理器**：创建 vCPU、批量读写寄存器（含段寄存器）、实模式/保护模式/长模式初始化
- **退出处理**：IO 端口、MMIO、CPUID、MSR、HLT、异常、APIC EOI
- **设备模型**：16550 串口（控制台输出）、IO 端口空间分发框架
- **CPUID 模型**：部分 Windows 版本的 `WinHvPlatform.dll` 不导出
  `WHvGetVirtualProcessorCpuidResult`，此时自动退回内置 x86-64 CPUID 表
  （GenuineIntel、PAE、长模式、1 核拓扑，不虚报 AVX/XSAVE）
- **Linux 内核直启**（boot protocol 2.15）：解析 bzImage 头 → 校验 0xAA55 / `HdrS`
  → 装载保护模式内核到 `pref_address` → 构造 boot_params 零页（e820 内存图 +
  cmdline + initrd）→ 构造 2MB 大页恒等映射页表 → 按 64 位入口约定
  （EFER.LME → CR4.PAE → CR3 → CR0.PG）跳转
- **环境诊断**：逐项检查 DLL / Hypervisor / 分区属性 / setup，错误码翻译成可读原因和修复建议
- **一键启用**：`tools/enable-whpx.cmd` 自提权脚本，界面里可一键拉起（UAC）
- **自检程序**：三个可离线跑的测试，不依赖 GUI：
  ```bash
  python -m winapk.core.whpx.selftest    # 真的启动 16 位客户机并向串口打印
  python -m winapk.core.whpx.linuxboot   # bzImage 解析 / e820 / 页表
  python -m winapk.core.whpx.cpuid       # CPUID 模型自洽性
  ```

尚未实现（见 `docs/ROADMAP.md`）：

- virtio-blk（系统盘/数据盘）、virtio-net（含 ADB 转发）、virtio-gpu（显示）
- 中断控制器（虚拟 LAPIC / IOAPIC）与定时器（PIT/HPET）
- Android 所需的 device tree / ACPI 描述

### ⚠️ 本机实测阻塞点（重要）

在 AMD Ryzen + VBS 环境下实测：

```
WHvCreatePartition                       → 成功
WHvSetPartitionProperty(ProcessorCount)  → 0x80070032（不支持该请求）
WHvSetupPartition                        → 0x80370304（分区配置无效）
```

原因是 **「Windows 虚拟机监控程序平台」可选功能处于禁用状态**（注册表中存在
`Microsoft-Windows-HyperV-OptionalFeature-HypervisorPlatform-Disabled-Package`）。
此时 QEMU 也会静默降级到 TCG（Hyper-V 虚拟处理器计数器为 0），所以"看起来能用、其实没用上硬件虚拟化"。

**开启方法**（管理员权限，需重启）——任选其一：

```text
双击 tools\enable-whpx.cmd          # 会自动请求管理员权限
```

或在界面里：主窗口「引擎自检」→「一键启用虚拟化（管理员）」。
脚本内部执行的是：

```powershell
# PowerShell（管理员）
Enable-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform -All
Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform -All
bcdedit /set hypervisorlaunchtype auto
```

重启后运行自检，`ProcessorCount 可设: True`、`分区 setup: True` 即表示自研内核可用：

```bash
python -m winapk.core.whpx.selftest
```

## 3. 镜像市场

程序内置镜像市场，严格区分两类资源：

| 类型 | 例子 | 能否在虚拟机启动 |
|---|---|---|
| **可启动镜像** | Android-x86 9.0-r2、Bliss OS 15.9.2（含 GApps） | ✅ 直接引导，装好即可用 ADB 装 APK |
| **真机固件** | [RomCloud](https://roms.lian86.top/)（小米/红米/一加/OPPO/Realme/魅族/联想/vivo/iQOO 官方包） | ❌ 与 SoC、设备树、bootloader 签名绑定，只能刷对应真机 |

> RomCloud 的包是**手机线刷/卡刷固件**，不是通用 GSI，物理上无法在虚拟机里启动。
> 程序里提供浏览器入口用于真机刷机，虚拟机请用「可启动镜像」或自定义链接。

下载支持断点续传、进度与速度显示；下载完成后可一键创建并启动虚拟机。

## 4. 镜像自动处理

`core/imageprep.py` 自动识别并转换，无需手工 simg2img：

- `*.iso` — 校验 ISO9660 魔数，作为光盘引导
- `*.img` — raw 磁盘镜像
- `*.img.xz / *.gz` — 自动解压
- `*.zip` — 自动提取其中最大的 img/iso
- **Android sparse image** — 纯 Python 实现 `simg2img`（raw/fill/dont-care/CRC32 分块），转换为 raw 后再启动

## 5. 应用安装与调试

- 「安装 APK」：自动下载 platform-tools（首次）、`adb connect 127.0.0.1:5555`、`adb install -r -g`
- 所有 VM 都有独立 ADB 端口，可多开并行调试
- 命令行同样可用：`adb connect 127.0.0.1:5555`

## 6. 与 AndVM 的能力对照

| 能力 | AndVM（安卓端） | WinApk（Windows） |
|---|---|---|
| 多系统版本 | Android 10–17 GSI | x86_64 可启动镜像（Android 9/11/12L） |
| 快照 | ✅ 保存运行状态 | ✅ QEMU 后端支持 `-snapshot`/内部快照 |
| ADB | ✅ | ✅ 端口转发 + 一键装 APK |
| 显卡 | 宿主 GPU（SoC） | QEMU: virtio-vga-gl（virgl）/ 标准 VGA |
| 网络 | 宿主网络 | 用户态 NAT + 端口转发 |
| 蓝牙 | 设备映射 | 仅支持 USB 蓝牙适配器透传（QEMU 无法模拟 BT 控制器） |
| 摄像头/GPS/传感器 | 设备映射 | 暂不支持 |
| Magisk/OTA | ✅ | 未实现（可手动在系统内刷） |
| 依赖 | 安卓 ARM64 手机 | Windows 10/11 + WHPX（或 QEMU） |

## 7. 开发

```bash
pip install -r requirements.txt
python run.py                       # 运行
python -m winapk.core.whpx.selftest # WHPX 内核自检（启动客户机）
python -m winapk.core.whpx.linuxboot  # 引导协议自测（纯离线）
python -m winapk.core.whpx.cpuid    # CPUID 模型自测（纯离线）
build.bat                           # 打包 dist/WinApk.exe
```

### 目录结构

```
winapk/
  core/
    whpx/            自研虚拟化内核
      consts.py        WHPX 常量与错误码翻译
      platform.py      ctypes 绑定 + 环境诊断（可选导出自动降级）
      vmm.py           分区/内存/vCPU/退出处理/长模式
      devices.py       串口 + IO 端口空间
      linuxboot.py     Linux 引导协议 2.15（bzImage/e820/页表）
      cpuid.py         内置 x86-64 CPUID 模型
      selftest.py      自检（真的跑客户机）
    qemu.py          QEMU 后端与命令行构建
    imageprep.py     镜像识别/解压/sparse 转换
    downloader.py    断点续传下载器
    roms.py          镜像源目录
    adb.py           ADB 封装
    store.py         虚拟机配置持久化
    settings.py      引擎选择等应用设置
  ui/                PySide6 界面（主窗口/镜像市场/设备设置/WHPX 控制台）
tools/
  enable-whpx.cmd    自提权的 WHPX 启用脚本
```

## 8. 许可证

MIT
