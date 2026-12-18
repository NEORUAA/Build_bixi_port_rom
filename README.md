# MIX Flip 2 · hongkong 系统移植

在 **Actions → Build bixi port → Run workflow** 填入两个官方全量 OTA 的 HTTPS 直链。构建结束后从 Artifacts 下载并解压，内层 ZIP 文件名包含两边的系统版本。

| 输入 | 设备 | 取用内容 |
| --- | --- | --- |
| bixi | MIX Flip 2 | 目标分区大小、product、扩展策略、启动链描述及原版镜像 |
| hongkong | 小米 18 Pro | system、system_ext、框架和 SystemUI |

保留 bixi 的 FlipHome、相机、指纹、折叠屏配置和机型标识。构建时从 hongkong 的 mi_ext 同步 HyperOS 版本号、名称、代号、Beta 和发布标记。底包版本可查 `ro.product.build.version.incremental`，框架版本可查 `ro.system.build.version.incremental`。

## 本地构建

准备 Python 3.11+、OpenSSL 3、curl、payload-dumper-go 2.1.0 和带 LZ4 的 erofs-utils 1.9.4。按底包、移植包的顺序指定 ZIP，文件名可以自定义。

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

## 保数据回官方

保留实际使用的移植 ZIP，收到更新的 bixi 官方全量包后执行只读检查。

```sh
python3 check_return.py /path/to/installed-port.zip /path/to/new-bixi.zip
```

检查以该移植包的 build.json 为准，核对机型、清除数据与降级标记、SDK、补丁日期、构建时间、整包签名、boot、vbmeta 和 vbmeta_system 回滚索引及 init_boot 是否存在。

当前产物为实验性分区镜像，无法通过系统更新器直接安装。仓库只构建和检查镜像。设备接受签名变化、锁屏解密、应用数据迁移和双向保数据启动仍需实测。stock 只能还原对应分区。移植包沿用原机启动环境，回官方全量包时需要为目标版本重新适配 KernelSU。

参考 [Build_houji_port_rom](https://github.com/YuKongA/Build_houji_port_rom)、[Action_Build_ROM](https://github.com/Kyuofox/Action_Build_ROM)、[Android 版本绑定](https://source.android.com/docs/security/features/keystore/version-binding) 和 [OTA 全量升级](https://source.android.com/docs/core/ota/tools)。
