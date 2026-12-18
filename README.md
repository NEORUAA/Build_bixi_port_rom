# MIX Flip 2 · hongkong 系统移植

在 **Actions → Build bixi port → Run workflow** 填入两个官方全量 OTA 的 HTTPS 直链。构建结束后从 Artifacts 下载并解压，内层 ZIP 文件名包含两边的系统版本。

| 输入 | 设备 | 取用内容 |
| --- | --- | --- |
| bixi | MIX Flip 2 | 目标分区大小、product、扩展策略、启动链描述及原版镜像 |
| hongkong | 小米 18 Pro | system、system_ext、框架和 SystemUI |

保留 bixi 的 FlipHome、相机、指纹、折叠屏配置和机型标识。构建时从 hongkong 的 mi_ext 同步 HyperOS 版本号、名称、代号、Beta 和发布标记。底包版本可查 `ro.product.build.version.incremental`，框架版本可查 `ro.system.build.version.incremental`。

## 本地构建

准备 Python 3.11+、OpenSSL 3、curl、payload-dumper-go 2.1.0、带 LZ4 的 erofs-utils 1.9.4 和 Android SDK Build Tools（aapt2、apksigner 和 Java）。将工具加入 PATH，或用 ANDROID_HOME 指定 SDK。按底包、移植包的顺序指定 ZIP，文件名可以自定义。

```sh
python3 build.py /path/to/bixi.zip /path/to/hongkong.zip
```

目录内各有一份以 bixi-ota_full- 和 hongkong-ota_full- 开头的 ZIP 时，也可运行 `python3 build.py /path/to/otas`。每次构建独立解包，校验小米签名和 payload 分区摘要。官方换证时需核验新证书。

当前适配相同 Android SDK 的全量 A/B 包。移植源安全补丁和 vbmeta_system 回滚索引须至少与底包相同。脚本会检查 SELinux 映射、EROFS 布局和分区容量。跨代系统或分区结构变化可能需要重新适配。

## 产物

`out/bixi-<底包版本>_hongkong-<移植源版本>.zip` 包含以下内容。

- `build.json` 记录两包的版本、SHA-256、SDK、补丁日期、时间戳和移植后的回滚索引。
- `port/` 和 `stock/` 分别包含移植版和底包的 system、system_ext、mi_ext、vbmeta_system、vbmeta。
- `SHA256SUMS` 用于校验镜像。

构建保持底包逻辑分区大小，重建 SHA-256 哈希树并省略 FEC。顶层 AVB 使用本地签名，替换 vbmeta_system 的链式公钥并更新 mi_ext 哈希树描述符。私钥保存在 work/port.pem，临时 Actions runner 每次生成新密钥。需要复用签名时请在同一本地环境保存密钥。

## 应用与功能扩展

每次构建会同时生成 `extras-<底包版本>_hongkong-<移植源版本>.zip`。构建只读取两份 OTA。应用来自 product 的 app、priv-app 和 data-app，保留原始 APK 签名。清单 `apps.json` 记录底包和移植源的 versionCode、来源路径及 SHA-256。

筛选范围见 `apps.py`。同路径、同包名、签名一致且移植源更新的单 APK 才会入选。跳过增加必需共享库、依赖独立 lib 目录或含 Flip/Fold 版本标记的应用。相机、外屏桌面、系统桌面、息屏显示、壁纸、折叠工具及机型专属服务继续使用 bixi 版本。

在已经运行对应移植系统的 bixi 上，使用 Android SDK Platform Tools 和 Python 安装。将扩展包中的 `install_apps.py` 与 `features.zip` 解压到本地，保留原扩展 ZIP。第一条命令预览更新，第二条提交安装。

```sh
python3 install_apps.py /path/to/extras.zip --serial SERIAL
python3 install_apps.py /path/to/extras.zip --serial SERIAL --apply
```

安装时只更新主用户已启用且版本较低的应用。Android 会再次检查签名，多个应用通过同一个安装事务提交。已升级的应用独立于功能模块。

在 KernelSU 管理器中安装 `features.zip` 后重启。模块从底包 XML 合并移植源提供的晕车缓解、二维码亮度限制、相册打印与截图分类、蓝牙配件及 AI 高清图标等开关。AI 高清图标要求底包包含图标插件和模型。WPS 插件随包校验签名及摘要。其他 NPU 插件沿用底包。实际功能依赖相应的应用版本、服务与外设。

模块启动时校验机型、两边版本和原始文件摘要。更换系统时请同步更新模块。停用模块并重启可恢复原始配置。

## 保数据回官方

保留实际使用的移植 ZIP，收到更新的 bixi 官方全量包后执行只读检查。

```sh
python3 check_return.py /path/to/installed-port.zip /path/to/new-bixi.zip
```

检查以该移植包的 build.json 为准，核对机型、清除数据与降级标记、SDK、补丁日期、构建时间、整包签名、boot、vbmeta 和 vbmeta_system 回滚索引及 init_boot 是否存在。

当前产物为实验性分区镜像，无法通过系统更新器直接安装。回官方前先停用功能模块。锁屏解密、应用数据迁移和回官方兼容性需按具体版本验证。stock 只能还原对应分区。移植包沿用原机启动环境，回官方全量包时需要为目标版本重新适配 KernelSU。

参考 [Build_houji_port_rom](https://github.com/YuKongA/Build_houji_port_rom)、[Action_Build_ROM](https://github.com/Kyuofox/Action_Build_ROM)、[Android 版本绑定](https://source.android.com/docs/security/features/keystore/version-binding) 和 [OTA 全量升级](https://source.android.com/docs/core/ota/tools)。
