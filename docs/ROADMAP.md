# WinApk 路线图

目标：在 Windows 上不依赖 QEMU，用自研 WHPX 内核启动 Android 系统。

## 阶段 0 — 虚拟化通路（已完成）

- [x] WinHvPlatform.dll ctypes 绑定
- [x] 分区创建 / 属性配置 / setup / 销毁
- [x] 客户机物理内存映射（VirtualAlloc + WHvMapGpaRange）
- [x] vCPU 创建、寄存器批量读写、实模式初始化
- [x] 退出处理：IO 端口、MMIO、CPUID、MSR、HLT
- [x] 16550 串口设备（控制台输出）
- [x] 环境诊断 + 错误码翻译 + 自检程序

> 阻塞：需启用 Windows 功能「Windows 虚拟机监控程序平台」（HypervisorPlatform），
> 否则 `WHvSetPartitionProperty(ProcessorCount)` 返回 0x80070032。
> 自提权脚本：`tools/enable-whpx.cmd`（界面里也可一键拉起）。

## 阶段 1 — 启动一个 Linux 内核（代码完成，待实机验证）

- [x] 解析 bzImage（setup_header，boot protocol 2.15）：0xAA55 / `HdrS` / 版本 / xloadflags
- [x] 构造零页：e820 内存图、cmdline、initrd 地址/大小
- [x] 恒等映射页表（PML4→PDPT→PD，2MB 大页，覆盖 4GB）
- [x] 64 位入口：EFER.LME → CR4.PAE → CR3 → CR0.PG|PE，`RIP=kernel+0x200`、`RSI=boot_params`
- [x] 内置 CPUID 模型（DLL 缺 `WHvGetVirtualProcessorCpuidResult` 时接管）
- [ ] 实机验证串口输出：`console=ttyS0 earlyprintk=serial`（需先启用 WHPX 功能）
- [ ] 中断：虚拟 LAPIC（xAPIC MMIO 0xFEE00000）+ 8259/IOAPIC 基本模拟
- [ ] 定时器：PIT / HPET 最小实现

验收：`vmlinuz + initramfs` 能在自研内核上启动到 shell。

> 注：Linux 内核在缺少定时器时会在 `calibrate_delay` 之后停住，
> 但 `earlyprintk=serial` 的日志会先打出来——这已足以验证引导链正确。

## 阶段 2 — virtio 设备模型

- [ ] virtio-pci 传输层（现代 + legacy）
- [ ] virtio-blk：raw/qcow2 后端，系统盘 + 数据盘
- [ ] virtio-net：用户态 NAT（TCP/UDP 转发，ADB 5555 端口映射）
- [ ] virtio-console：与宿主控制台双向交互
- [ ] virtio-gpu：2D 帧缓冲 → Qt 窗口显示（3D 需要 virgl，后续）
- [ ] virtio-input：键鼠映射

验收：Linux 能挂载根文件系统、ping 通、窗口显示画面。

## 阶段 3 — Android 引导

- [ ] 设备树/ACPI 描述（Android 期望的设备节点）
- [ ] initrd 与 system/vendor 分区布局（super 分区或独立分区）
- [ ] Android 必需的属性与服务（property service、binder 无宿主依赖）
- [ ] ADB over TCP 打通（guest adbd ↔ 宿主端口）
- [ ] 图形栈：SurfaceFlinger 软件渲染 → 显示到窗口

验收：开机进入桌面，`adb install` 成功安装并启动 APK。

## 阶段 4 — 体验对齐 AndVM

- [ ] 快照：保存/恢复完整内存 + 设备状态（暂停继续）
- [ ] 多开与资源配额
- [ ] 设备映射：摄像头/麦克风/GPS/传感器（宿主 vs 虚拟 vs 关闭）
- [ ] GPU 加速：virgl / Venus（若 Windows 端 OpenGL/Vulkan 可用）
- [ ] 蓝牙：USB 适配器透传（或自建 HCI 模拟）
- [ ] 镜像市场扩充（LineageOS / PixelOS 可启动包）

## 阶段 5 — 多引擎整合（已完成）

- [x] 统一后端层：诊断 / 能力矩阵 / 启动计划（`core/backends/`）
- [x] VirtualBox 后端：VBoxManage 创建 VM、VDI 转换、NAT/ADB 转发、USB 过滤、快照
- [x] Hyper-V 后端：PowerShell Gen2 VM、VHD 转换、虚拟交换机、portproxy、检查点
- [x] 引擎中心：四引擎并排诊断、修复入口、任意切换
- [x] 设备设置按引擎能力禁用不支持项
- [x] 外部 VM 运行时：命令序列执行 + 状态轮询 + 关机

> VirtualBox / Hyper-V 属于「可立即使用」的实用路线；WHPX 自研内核继续按阶段 1–4 推进。

## 风险与备选

| 风险 | 说明 | 备选 |
|---|---|---|
| WHPX 分区不可用 | 未启用 HypervisorPlatform 功能，或宿主本身是虚拟机且未开嵌套虚拟化 | 引导用户开启功能；或切到 QEMU 后端 |
| Android 对设备模型要求高 | binder、ashmem、GPU 等依赖宿主内核特性 | 先用 Linux + 桌面验证设备模型，再逐步替换为 Android 用户空间 |
| 图形性能 | 无 GPU 透传时只能软件渲染 | virgl（OpenGL）→ Venus（Vulkan）→ 直通（后续） |
