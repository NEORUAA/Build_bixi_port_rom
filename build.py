import argparse
import base64
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

import apps
import features
import ota
import policy

WORK = Path("work")
AVB = WORK / "avbtool.py"
PARTS = ("system", "system_ext", "vbmeta_system", "vbmeta", "mi_ext")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(*args):
    subprocess.run(args, check=True)


def avb(*args):
    run(sys.executable, AVB, *args)


def prepare():
    WORK.mkdir(exist_ok=True)
    if not AVB.exists():
        url = ("https://android.googlesource.com/platform/external/avb/+/"
               "761178607206f4cb2af79ed9eec52d8cbd814adb/avbtool.py?format=TEXT")
        AVB.write_bytes(base64.b64decode(subprocess.check_output(["curl", "-fsSL", url])))
    if digest(AVB) != "e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b":
        raise ValueError("Unexpected avbtool.py")
    sys.path.insert(0, str(WORK.resolve()))


def parse(path):
    import avbtool

    handler = avbtool.ImageHandler(str(path), read_only=True)
    _, header, descriptors, _ = avbtool.Avb()._parse_image(handler)
    if not avbtool.verify_vbmeta_signature(header, path.read_bytes()):
        raise ValueError(f"Bad signature: {path}")
    return descriptors


def properties(folder, image="vbmeta_system.img"):
    import avbtool

    return {d.key: d.value.decode() for d in parse(folder / image)
            if isinstance(d, avbtool.AvbPropertyDescriptor)}


def version(props):
    fingerprint = props["com.android.build.product.fingerprint"]
    value = fingerprint.split(":")[1].split("/")[-1]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        raise ValueError("Invalid product version")
    return value


def rebuild(part, dest, base, donor, props):
    image = dest / (part + ".img")
    source = (base if part == "mi_ext" else donor) / image.name
    size = (base / image.name).stat().st_size
    shutil.copyfile(source, image)
    avb("erase_footer", "--image", image)
    if part == "system_ext":
        policy.overlay(base / image.name, image)
        policy.restore_root_label(source, image)
    elif part == "mi_ext":
        policy.sync_version(donor / image.name, image, version(props))
        policy.restore_root_label(source, image)
        props = properties(base, "vbmeta.img")
    run("fsck.erofs", "--extract", image)
    prefix = f"com.android.build.{part}."
    arguments = []
    for name, value in props.items():
        if name.startswith(prefix):
            arguments.extend(["--prop", f"{name}:{value}"])
    if prefix + "security_patch" not in props:
        raise ValueError(f"Missing patch level: {part}")
    avb("add_hashtree_footer", "--image", image, "--partition_name", part,
        "--partition_size", str(size), "--hash_algorithm", "sha256",
        "--do_not_generate_fec", "--salt", digest(source), *arguments)
    if image.stat().st_size != size:
        raise ValueError(f"Size mismatch: {part}")


def sign(dest, base, indexes):
    key = WORK / "port.pem"
    if not key.exists():
        run("openssl", "genrsa", "-out", key, "4096")
    public = dest / "port.avbpubkey"
    avb("extract_public_key", "--key", key, "--output", public)
    common = ["--algorithm", "SHA256_RSA4096", "--key", key, "--padding_size", "4096"]
    child = dest / "vbmeta_system.img"
    product = dest / "product.img"
    os.link(base / product.name, product)
    avb("make_vbmeta_image", *common, "--output", child, "--rollback_index", str(indexes["vbmeta_system"]),
        "--include_descriptors_from_image", product,
        "--include_descriptors_from_image", dest / "system.img",
        "--include_descriptors_from_image", dest / "system_ext.img")
    avb("verify_image", "--image", child, "--key", key)
    product.unlink()

    # Preserve all hardware descriptors except the rebuilt mi_ext hash tree.
    import avbtool

    handler = avbtool.ImageHandler(str(dest / "mi_ext.img"), read_only=True)
    entries = avbtool.Avb()._parse_image(handler)[2]
    updated, = [d for d in entries if getattr(d, "partition_name", "") == "mi_ext"]
    original = base / "vbmeta.img"
    descriptors = parse(original)
    chain, = [d for d in descriptors if getattr(d, "partition_name", "") == "vbmeta_system"]
    before = chain.encode()
    chain.public_key = public.read_bytes()
    template = dest / "template.img"
    data = original.read_bytes().replace(before, chain.encode(), 1)
    old, = [d for d in descriptors if getattr(d, "partition_name", "") == "mi_ext"]
    if len(old.encode()) != len(updated.encode()) or data.count(old.encode()) != 1:
        raise ValueError("Unexpected mi_ext descriptor layout")
    template.write_bytes(data.replace(old.encode(), updated.encode(), 1))
    descriptors[descriptors.index(old)] = updated
    top = dest / "vbmeta.img"
    avb("make_vbmeta_image", *common, "--output", top, "--rollback_index",
        str(indexes["vbmeta"]), "--include_descriptors_from_image", template)
    template.unlink()
    if sorted(d.encode() for d in descriptors) != sorted(d.encode() for d in parse(top)):
        raise ValueError("Unexpected changes to bixi AVB descriptors")


def package_extras(base, donor, dest, info):
    for root in (base, donor):
        for part, folder in (("product", "prod"), ("mi_ext", "mix")):
            run("fsck.erofs", "--no-preserve", f"--extract={root / folder}", root / f"{part}.img")
    items = apps.select(base / "prod", donor / "prod")
    print(f"Selected {len(items)} signed updates")
    features.module(dest / "features.zip", base, donor, info)
    name = f"extras-{info['bixi']['version']}_hongkong-{info['hongkong']['version']}.zip"
    with zipfile.ZipFile(dest / name, "w") as archive:
        apps.write_apps(archive, donor / "prod", info, items)
        archive.write(dest / "features.zip", "features.zip")
        archive.write("install_apps.py")
    with zipfile.ZipFile(dest / name) as archive:
        if archive.testzip() is not None:
            raise ValueError("Extras ZIP verification failed")
    return dest / name


def package_images(base, donor, dest, info):
    base_props = properties(base)
    props = properties(donor)
    info["bixi"]["version"] = version(base_props)
    info["hongkong"]["version"] = version(props)
    indexes = {part: ota.rollback(base, part) for part in ("boot", "vbmeta", "vbmeta_system")}
    donor_index = ota.rollback(donor, "vbmeta_system")
    if donor_index < indexes["vbmeta_system"]:
        raise ValueError("Donor vbmeta_system rollback index is lower than the base")
    indexes["vbmeta_system"] = donor_index
    info["rollback"] = indexes
    for part in ("system", "system_ext"):
        if props[f"com.android.build.{part}.security_patch"] != info["hongkong"]["patch"]:
            raise ValueError(f"Inconsistent donor patch level: {part}")
        rebuild(part, dest, base, donor, props)
    rebuild("mi_ext", dest, base, donor, props)
    sign(dest, base, indexes)
    output = Path("out")
    output.mkdir(exist_ok=True)
    name = f"bixi-{info['bixi']['version']}_hongkong-{info['hongkong']['version']}.zip"
    package = dest / name
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("build.json", json.dumps(info, indent=2))
        checksums = []
        for folder, root in (("port", dest), ("stock", base)):
            for part in PARTS:
                path = root / (part + ".img")
                member = folder + "/" + path.name
                archive.write(path, member)
                checksums.append(f"{digest(path)}  {member}\n")
        archive.writestr("SHA256SUMS", "".join(checksums))
    with zipfile.ZipFile(package) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP verification failed")
    extras = package_extras(base, donor, dest, info)
    extras.replace(output / extras.name)
    package.replace(output / name)
    print(output / name)


def main(base_zip, donor_zip):
    info = {"bixi": ota.metadata(base_zip, "bixi"),
            "hongkong": ota.metadata(donor_zip, "hongkong")}
    if info["bixi"]["sdk"] != info["hongkong"]["sdk"]:
        raise ValueError("Android SDK levels differ")
    if info["hongkong"]["patch"] < info["bixi"]["patch"]:
        raise ValueError("Donor security patch is older than the base")
    prepare()
    with tempfile.TemporaryDirectory(dir=WORK) as temp:
        dest = Path(temp)
        base = dest / "bixi"
        donor = dest / "hongkong"
        info["bixi"]["sha256"] = ota.extract(base_zip, base, (*PARTS, "product", "boot"))
        info["hongkong"]["sha256"] = ota.extract(donor_zip, donor, ("system", "system_ext", "vbmeta_system", "mi_ext", "product"))
        package_images(base, donor, dest, info)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("bixi", type=Path, help="Base OTA ZIP or directory containing both OTAs")
    parser.add_argument("hongkong", type=Path, nargs="?", help="Donor OTA ZIP")
    args = parser.parse_args()
    if args.hongkong is None:
        directory = args.bixi
        paths = []
        for device in ("bixi", "hongkong"):
            matches = list(directory.glob(device + "-ota_full-*.zip"))
            if len(matches) != 1:
                parser.error("Specify both ZIP files explicitly when multiple versions are present")
            paths.append(matches[0])
        main(*paths)
    else:
        main(args.bixi, args.hongkong)
