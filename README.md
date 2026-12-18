# MIX Flip 2 · hongkong 系统移植

实验性 Android 17 分区包。当前完成镜像构建、实机只读挂载和混合 SELinux 策略编译，双向保数据启动待验证。

| 来源 | 版本 | 用途 |
| --- | --- | --- |
| bixi | OS4.0.5.0.XOHCNXM | product、折叠屏配置、硬件层、扩展策略和原机启动链描述 |
| hongkong | OS4.0.100.1.XFRCNXM | system、system_ext、框架和 SystemUI |

保留 bixi 的 FlipHome、相机、mi_ext 和机型标识。设置里的整机版本可能仍显示 bixi 版本，框架版本可查 `ro.system.build.version.incremental`。

## 构建

本地准备 Python 3.11+、OpenSSL 3、curl、payload-dumper-go 2.1.0 和带 LZ4 的 erofs-utils 1.9.4。将两份原名全量 ZIP 放在同一目录中，分别只放一个版本。

```sh
python3 build.py /path/to/otas
```

首次构建校验 OTA 和分区 SHA-256，后续按分区摘要复用缓存。Actions 支持手动输入两份公开 HTTPS 下载地址。每台构建机首次运行会生成独立的 work/port.pem，临时 runner 每次生成新密钥。需要复用签名时应在同一台本地机器保存密钥。

产物 `out/bixi-hongkong.zip` 包含 port 和 stock 两组原始分区镜像及 SHA256SUMS。每组仅含 system、system_ext、vbmeta_system、vbmeta。该 ZIP 仅供解包研究，系统更新器无法直接安装。stock 对应原始分区，无法还原已升级的密钥和应用数据。

构建保留原逻辑分区大小，重建 SHA-256 哈希树并省略 FEC。顶层 AVB 使用本地签名，仅替换 vbmeta_system 的链式公钥。boot、init_boot、vendor_boot、userdata 和 metadata 均由手机保留。设备需保持解锁。当前 KernelSU 位于已修改的启动环境，刷官方全量包时需按目标版本重新适配 init_boot。

## 保数据回官方

仅考虑适用于 bixi 的更新全量 OTA。收到新包后先在本地执行只读检查。

```sh
python3 check_return.py /path/to/bixi-full.zip
```

检查机型、全量包标记、清除数据与降级标记、SDK、补丁日期、构建时间、整包 CMS 签名、boot 和 vbmeta_system 回滚索引及 init_boot 是否存在。签名证书固定为当前 bixi 官方包证书。官方换证需重新核验。

当前官方补丁为 2026-11-01，移植系统为 2026-12-01。移植后旧版密钥可能失效。通过上述检查仍需验证设备接受签名变化、锁屏解密、应用数据迁移和 KernelSU。完成这些验证前，仓库只生成镜像，避免自动写入主力机。

参考 [Build_houji_port_rom](https://github.com/YuKongA/Build_houji_port_rom)、[Action_Build_ROM](https://github.com/Kyuofox/Action_Build_ROM)、[Android 版本绑定](https://source.android.com/docs/security/features/keystore/version-binding) 和 [OTA 全量升级](https://source.android.com/docs/core/ota/tools)。
