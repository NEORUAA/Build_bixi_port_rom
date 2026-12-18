# MIX Flip 2 · hongkong 系统移植

在 **Actions → Build bixi port → Run workflow** 填入两个官方全量 OTA 的 HTTPS 直链。构建通过后自动发布到 [Releases](https://github.com/NEORUAA/Build_bixi_port_rom/releases)。下载同一版本的全部分卷，用 7-Zip 从 `.zip.001` 打开并解压。也可按发布说明合并分卷，校验完整 ZIP 后再解压。

| 输入 | 设备 | 取用内容 |
| --- | --- | --- |
| bixi | MIX Flip 2 | 目标分区大小、product、扩展策略、启动链描述及原版镜像 |
| hongkong | 小米 18 Pro | system、system_ext、框架和 SystemUI |

保留 bixi 的 FlipHome、相机、指纹、折叠屏配置和机型标识。构建时从 hongkong 的 mi_ext 同步 HyperOS 版本号、名称、代号、Beta 和发布标记。底包版本可查 `ro.product.build.version.incremental`，框架版本可查 `ro.system.build.version.incremental`。

## 本地构建

准备 Python 3.11+、OpenSSL 3、curl、payload-dumper-go 2.1.0、带 LZ4 的 erofs-utils 1.9.4、[lptools](https://github.com/sekaiacg/lptools/releases/tag/lptools-260109)（lpmake、lpdump、lpunpack、simg2img）和 Android SDK Build Tools（aapt2、apksigner 和 Java）。将工具加入 PATH，或用 ANDROID_HOME 指定 SDK。按底包、移植包的顺序指定 ZIP，文件名可以自定义。

```sh
python3 build.py /path/to/bixi.zip /path/to/hongkong.zip
```

目录内各有一份以 bixi-ota_full- 和 hongkong-ota_full- 开头的 ZIP 时，也可运行 `python3 build.py /path/to/otas`。每次构建独立解包，校验小米签名和 payload 分区摘要。官方换证时需核验新证书。

当前适配相同 Android SDK 的全量 A/B 包。移植源安全补丁和 vbmeta_system 回滚索引须至少与底包相同。脚本会检查 SELinux 映射、EROFS 布局和分区容量。跨代系统或分区结构变化可能需要重新适配。

## 一体包

构建输出 `out/bixi-super-<底包版本>_hongkong-<移植源版本>.zip`，解压后使用 fastboot 刷入。应用和功能随系统加载，无需安装模块或运行应用安装脚本。

| 文件 | 内容 |
| --- | --- |
| super.img | Android sparse 镜像，包含全部 9 个逻辑分区 |
| vbmeta.img、vbmeta_system.img | 本次构建配套的 AVB 校验信息 |
| build.json | 两包来源、分区字节数、应用清单、功能配置与回滚索引 |
| SHA256SUMS | 三张镜像的 SHA-256 |

物理 super 容量按 bixi 的 11 GiB 布局设置，采用 Virtual A/B。构建按每个镜像加上 AVB 后的大小分配逻辑分区，超过分区组上限时停止。打包后解开 sparse 镜像，读取两份槽位元数据并逐个提取 A 槽分区校验 SHA-256。

- system 和 system_ext 来自 hongkong，扩展 SELinux 策略沿用 bixi。
- product 基于 bixi 重建。按两份 OTA 的包名、路径、签名、versionCode 和依赖筛选单 APK，直接替换预装文件并移除对应的旧 oat 目录。设备上已有的应用更新可能优先加载。
- mi_ext 写入版本信息、软件功能配置和匹配的 WPS 插件。AI 高清图标沿用底包的图标模型。保留原机相机、FlipHome、息屏、壁纸、桌面、折叠屏及硬件加速配置。
- odm、vendor、vendor_dlkm、system_dlkm、mi_product 直接取自 bixi。

重建的分区使用 SHA-256 哈希树，省略 FEC。本地签名密钥存放在 `work/port.pem`，临时 Actions runner 每次生成新密钥。

## 刷入范围

适用于已解锁的 Xiaomi MIX Flip 2（bixi）。构建底包版本标明镜像来源。包内仅 A 槽包含系统数据，刷入后必须从 A 槽启动。

刷入前在 bootloader fastboot 模式下运行 `fastboot getvar current-slot`，确认没有待合并的 OTA 快照，并核对机型、分区容量及文件摘要。

- 当前为 A 槽时，确认现有启动镜像和固件兼容本包。使用构建底包对应的固件最便于核对。
- 当前为 B 槽时，先核实 A 槽的 boot、init_boot、vendor_boot 等启动镜像、固件及所需的 KernelSU 补丁。B 槽的启动镜像和补丁不会随切槽迁移。若无法确认 A 槽可用，请先暂停刷入。写入 super 会覆盖原 B 槽的逻辑分区。

使用过旧版 Bixi HyperOS Features 的设备请先停用该模块。确认以上条件后依次写入同一构建的镜像。

```sh
fastboot flash super super.img
fastboot flash vbmeta_system_a vbmeta_system.img
fastboot flash vbmeta_a vbmeta.img
```

三次写入均成功后，若当前为 B 槽，执行 `fastboot set_active a`。再次运行 `fastboot getvar current-slot`，确认返回 `a` 后执行 `fastboot reboot`。

刷入命令保留现有 boot、init_boot、vendor_boot、userdata 和 metadata。跨固件版本及从 B 槽起刷的场景仍待实测。

## 保数据回官方

保留实际使用的移植 ZIP，收到更新的 bixi 官方全量包后执行只读检查。

```sh
python3 check_return.py /path/to/installed-port.zip /path/to/new-bixi.zip
```

检查以该移植包的 build.json 为准，核对机型、清除数据与降级标记、SDK、补丁日期、构建时间、整包签名、boot、vbmeta 和 vbmeta_system 回滚索引及 init_boot 是否存在。

当前产物为实验性分区镜像，无法通过系统更新器直接安装。锁屏解密、应用数据迁移和回官方兼容性需按具体版本验证。移植包沿用原机启动环境，回官方全量包时需要为目标版本重新适配 KernelSU。

参考 [Build_houji_port_rom](https://github.com/YuKongA/Build_houji_port_rom)、[Action_Build_ROM](https://github.com/Kyuofox/Action_Build_ROM)、[Android 版本绑定](https://source.android.com/docs/security/features/keystore/version-binding) 和 [OTA 全量升级](https://source.android.com/docs/core/ota/tools)。
