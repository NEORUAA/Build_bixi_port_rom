import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

import policy

WORK = Path("work")
AVB = WORK / "avbtool.py"
BASE = WORK / "bixi"
DONOR = WORK / "hongkong"
OTA = {
    "bixi": "85de67dbcbf976b1266d68ec2d0ee8670d389b321940378d6c389c2594b0cbb3",
    "hongkong": "2741e23ba56162acdd37fb5138396912e9085f98cd64d6fb80956d11bf832fa1",
}
IMAGES = {
    BASE / "system.img": "4ec6bfe57462b70c7a7f8bba8addd75d539746d4fb95081f8fd4c98f709d7994",
    BASE / "system_ext.img": "6d07ebebe6bd8232c937cd6a7fb9c9b823a2016f7b3eba89d85fd7360b539afc",
    BASE / "product.img": "a85e41ad345c8c792ffdca1697fdc9dd26e86f70e4b6ad15b612647a8f33f26b",
    BASE / "vbmeta.img": "dfeddf70bfee88efe10eeecebae388d793e24b72e1bfce47ac68dfe1082aa11b",
    BASE / "vbmeta_system.img": "9beded6addafd05ba012a0d41cc7a68c48c8345f73da08bb8d675bc35fda9e59",
    DONOR / "system.img": "67f83dfaff3d8257f9fa0df0c3406383138b5de03bb01c3043ac54058a6cb6b9",
    DONOR / "system_ext.img": "ba7f2d6cd6bf76fca5ef9db75377c3592b40d5b6b197e1df16757e11871a40be",
}
PARTS = ("system", "system_ext", "vbmeta_system", "vbmeta")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(*args):
    subprocess.run(args, check=True)


def avb(*args):
    run(sys.executable, AVB, *args)


def prepare(directory):
    WORK.mkdir(exist_ok=True)
    if not AVB.exists():
        url = ("https://android.googlesource.com/platform/external/avb/+/"
               "761178607206f4cb2af79ed9eec52d8cbd814adb/avbtool.py?format=TEXT")
        import base64
        AVB.write_bytes(base64.b64decode(subprocess.check_output(["curl", "-fsSL", url])))
    if digest(AVB) != "e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b":
        raise ValueError("Unexpected avbtool.py")
    for name, expected in OTA.items():
        images = [p for p in IMAGES if p.parent.name == name]
        if not all(p.exists() and digest(p) == IMAGES[p] for p in images):
            ota, = directory.glob(name + "-ota_full-*.zip")
            if digest(ota) != expected:
                raise ValueError(f"Unexpected OTA: {ota}")
            with tempfile.TemporaryDirectory(dir=WORK) as temp:
                run("payload-dumper-go", "-q", "-p", ",".join(p.stem for p in images),
                    "-o", temp, ota)
                (WORK / name).mkdir(exist_ok=True)
                for image in images:
                    source = Path(temp) / image.name
                    if digest(source) != IMAGES[image]:
                        raise ValueError(f"Unexpected image: {image}")
                    source.replace(image)


def rebuild(part, dest):
    image = dest / (part + ".img")
    source = DONOR / image.name
    size = (BASE / image.name).stat().st_size
    shutil.copyfile(source, image)
    avb("erase_footer", "--image", image)
    if part == "system_ext":
        policy.overlay(BASE / image.name, image)
        policy.restore_root_label(source, image)
    run("fsck.erofs", "--extract", image)
    fingerprint = "Xiaomi/missi/missi:17/CP2A.260605.016/17OS4.1.261212.180001712.QCPECN.S:user/release-keys"
    prefix = f"com.android.build.{part}."
    avb("add_hashtree_footer", "--image", image, "--partition_name", part,
        "--partition_size", str(size), "--hash_algorithm", "sha256",
        "--do_not_generate_fec", "--salt", IMAGES[source],
        "--prop", prefix + "os_version:17", "--prop", prefix + "fingerprint:" + fingerprint,
        "--prop", prefix + "security_patch:2026-12-01")
    if image.stat().st_size != size:
        raise ValueError(f"Size mismatch: {part}")


def sign(dest):
    sys.path.insert(0, str(WORK.resolve()))
    import avbtool

    key = WORK / "port.pem"
    if not key.exists():
        run("openssl", "genrsa", "-out", key, "4096")
    public = dest / "port.avbpubkey"
    avb("extract_public_key", "--key", key, "--output", public)
    common = ["--algorithm", "SHA256_RSA4096", "--key", key, "--padding_size", "4096"]
    child = dest / "vbmeta_system.img"
    product = dest / "product.img"
    os.link(BASE / product.name, product)
    avb("make_vbmeta_image", *common, "--output", child, "--rollback_index", "1796083200",
        "--include_descriptors_from_image", product,
        "--include_descriptors_from_image", dest / "system.img",
        "--include_descriptors_from_image", dest / "system_ext.img")
    avb("verify_image", "--image", child, "--key", key)
    product.unlink()

    def parse(path):
        handler = avbtool.ImageHandler(str(path), read_only=True)
        _, header, descriptors, _ = avbtool.Avb()._parse_image(handler)
        if not avbtool.verify_vbmeta_signature(header, path.read_bytes()):
            raise ValueError(f"Bad signature: {path}")
        return descriptors

    # Only change the chained key for vbmeta_system. Keep boot and recovery keys.
    original = BASE / "vbmeta.img"
    descriptors = parse(original)
    chain, = [d for d in descriptors if getattr(d, "partition_name", "") == "vbmeta_system"]
    before = chain.encode()
    chain.public_key = public.read_bytes()
    template = dest / "template.img"
    template.write_bytes(original.read_bytes().replace(before, chain.encode(), 1))
    top = dest / "vbmeta.img"
    avb("make_vbmeta_image", *common, "--output", top, "--include_descriptors_from_image", template)
    template.unlink()
    if sorted(d.encode() for d in descriptors) != sorted(d.encode() for d in parse(top)):
        raise ValueError("Unexpected changes to bixi AVB descriptors")


def main(directory):
    prepare(directory)
    output = Path("out")
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as temp:
        dest = Path(temp)
        for part in ("system", "system_ext"):
            rebuild(part, dest)
        sign(dest)
        package = dest / "bixi-hongkong.zip"
        with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_STORED) as archive:
            checksums = []
            for folder, root in (("port", dest), ("stock", BASE)):
                for part in PARTS:
                    path = root / (part + ".img")
                    name = folder + "/" + path.name
                    archive.write(path, name)
                    checksums.append(f"{digest(path)}  {name}\n")
            archive.writestr("SHA256SUMS", "".join(checksums))
        with zipfile.ZipFile(package) as archive:
            if archive.testzip() is not None:
                raise ValueError("ZIP verification failed")
        package.replace(output / package.name)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
