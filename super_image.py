"""Build a sparse bixi Virtual A/B super image and verify every active partition."""
import json
from pathlib import Path
import subprocess
import tempfile

from apps import sha

# Physical geometry and group ceiling from bixi LP metadata, independent of OTA version.
TARGET = "a"
SIZE = 11 * 1024**3
LIMIT = SIZE - 10 * 1024**2
HARDWARE = ("odm", "vendor", "vendor_dlkm", "system_dlkm", "mi_product")
SYSTEM = ("system", "system_ext", "product", "mi_ext")


def pack(base, dest):
    images = {name: base / f"{name}.img" for name in HARDWARE}
    images.update({name: dest / f"{name}.img" for name in SYSTEM})
    sizes = {name: path.stat().st_size for name, path in images.items()}
    if any(size <= 0 or size % 4096 for size in sizes.values()):
        raise ValueError("Logical partitions must be nonempty and block aligned")
    used = sum(sizes.values())
    if used > LIMIT:
        raise ValueError(f"bixi group exceeds capacity by {used - LIMIT} bytes")
    print(f"Logical partitions: {used} bytes, {LIMIT - used} bytes available")
    output = dest / "super.img"
    args = ["lpmake", "--metadata-size", "65536", "--metadata-slots", "3",
            "--block-size", "4096", "--device", f"super:{SIZE}:4096:0",
            "--virtual-ab", "--sparse", "--output", output]
    for slot in ("a", "b"):
        group = f"qti_dynamic_partitions_{slot}"
        args.extend(["--group", f"{group}:{LIMIT}"])
        for name, path in images.items():
            size = sizes[name] if slot == TARGET else 0
            args.extend(["--partition", f"{name}_{slot}:readonly:{size}:{group}"])
            if size:
                args.extend(["--image", f"{name}_{slot}={path}"])
    subprocess.run(args, check=True)
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        raw = Path(temp) / "super.raw"
        subprocess.run(["simg2img", output, raw], check=True)
        if raw.stat().st_size != SIZE:
            raise ValueError("Unexpected expanded super size")
        other = "b" if TARGET == "a" else "a"
        for slot in ("0", "1"):
            layout = json.loads(subprocess.check_output(["lpdump", "-j", "-s", slot, raw]))
            actual = {p["name"]: int(p.get("size", 0)) for p in layout["partitions"]}
            for name, size in sizes.items():
                if actual.get(f"{name}_{TARGET}") != size or actual.get(f"{name}_{other}") != 0:
                    raise ValueError(f"Incorrect {name} allocation in metadata {slot}")
        for name, path in images.items():
            subprocess.run(["lpunpack", "-p", f"{name}_{TARGET}", raw, temp], check=True)
            unpacked = Path(temp) / f"{name}_{TARGET}.img"
            if sha(unpacked) != sha(path):
                raise ValueError(f"Super round trip failed: {name}")
            unpacked.unlink()
            print(f"Verified {name}: {sizes[name]}")
    return sizes
