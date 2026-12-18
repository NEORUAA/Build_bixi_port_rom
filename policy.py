import io
import subprocess
import tarfile

POLICY = {
    "system_ext_sepolicy.cil": "system_file",
    "system_ext_sepolicy_and_mapping.sha256": "system_file",
    "mapping/202604.cil": "system_file",
    "system_ext_file_contexts": "file_contexts_file",
    "system_ext_property_contexts": "property_contexts_file",
    "system_ext_seapp_contexts": "seapp_contexts_file",
    "system_ext_service_contexts": "service_contexts_file",
    "userdebug_plat_sepolicy.cil": "sepolicy_file",
}


def read_file(image, path):
    return subprocess.check_output(["dump.erofs", "--cat", "--path=/" + path, image])


def overlay(base, target):
    data = io.BytesIO()
    files = {}
    with tarfile.open(fileobj=data, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for directory in (".", "etc", "etc/selinux", "etc/selinux/mapping"):
            info = tarfile.TarInfo(directory)
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            info.mtime = 1230768000
            if directory != ".":
                info.pax_headers["SCHILY.xattr.security.selinux"] = "u:object_r:system_file:s0\0"
            archive.addfile(info)
        for name, label in POLICY.items():
            path = "etc/selinux/" + name
            content = read_file(base, path)
            files[path] = content
            info = tarfile.TarInfo(path)
            info.size = len(content)
            info.mtime = 1230768000
            info.pax_headers["SCHILY.xattr.security.selinux"] = f"u:object_r:{label}:s0\0"
            archive.addfile(info, io.BytesIO(content))
    subprocess.run(["mkfs.erofs", "--incremental=data", "--tar=f", "-zlz4hc",
                    "-T1230768000", "-b4096", target], input=data.getvalue(), check=True)
    for path, content in files.items():
        if read_file(target, path) != content:
            raise ValueError(f"Failed to restore {path}")


def restore_root_label(source, target):
    # The pinned donor uses a compact root inode at NID 43 and one shared
    # xattr. Incremental tar import reserves its space but clears the reference.
    offset = 43 * 32 + 32
    with source.open("rb") as original, target.open("r+b") as result:
        original.seek(offset)
        label = original.read(16)
        result.seek(offset)
        current = result.read(16)
        if current == label:
            return
        if label.hex() != "fff7ffff010000000000000037010000" or current[4:] != bytes(12):
            raise ValueError("Unexpected EROFS root xattr layout")
        result.seek(offset)
        result.write(label)
        update_checksum(result)


def update_checksum(image):
    image.seek(1024)
    block = bytearray(image.read(3072))
    block[4:8] = bytes(4)
    crc = 0xffffffff
    for value in block:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82f63b78 if crc & 1 else 0)
    image.seek(1028)
    image.write(crc.to_bytes(4, "little"))
