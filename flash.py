"""Bixi data-preserving fastboot installer."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys

# Review new physical targets before allowing writes. Never flash arbitrary files.
ORDER = """
abl xbl xbl_config cpucp_dtb shrm aop aop_config tz devcfg featenabler hyp
uefi uefisecapp spuservice modem modemfirmware bluetooth dsp keymaster qupfw
multiimgoem multiimgqti cpucp pdp_cdb soccp_debug soccp_dcd pdp xbl_ramdump
imagefv pvmfw init_boot idmanager super vendor_boot dtbo vm-bootsys
vbmeta_system vbmeta recovery boot countrycode
""".split()
SYSTEM = ("super", "vbmeta_system", "vbmeta")
REQUIRED = {"boot", "init_boot", "vendor_boot", "dtbo", "recovery"}
ROOT = Path(__file__).resolve().parent


def image(part, mode):
    if part in SYSTEM:
        return f"{part}.img"
    if part == "init_boot" and mode == "ksu":
        return "firmware-update/init_boot-kernelsu.img"
    return f"firmware-update/{part}.img"


def verify(root):
    sums = {}
    for line in (root / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        if name in sums or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid checksum manifest")
        sums[name] = digest
    info = json.loads((root / "build.json").read_text())
    parts = set(info["firmware"])
    if not REQUIRED <= parts <= set(ORDER).difference(SYSTEM):
        raise ValueError("Unexpected firmware layout")
    if info["bixi"]["device"] != "bixi" or info["target_slot"] not in ("a", "b"):
        raise ValueError("Unexpected device or slot")
    names = {image(p, "stock") for p in parts.union(SYSTEM)} | {"build.json", "flash.py"}
    if info.get("kernelsu"):
        names.add(image("init_boot", "ksu"))
    for name in sorted(names):
        path = root / name
        if path.is_symlink() or not path.stat().st_size:
            raise ValueError(f"Invalid file: {name}")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sums.get(name):
                raise ValueError(f"Checksum mismatch: {name}")
    with (root / "super.img").open("rb") as stream:
        magic, major, _, _, _, block, blocks = struct.unpack("<I4HII", stream.read(20))
    if magic != 0xed26ff3a or major != 1 or block * blocks != info["super_size"]:
        raise ValueError("Invalid sparse super image")
    return info


def parse_vars(output):
    result = {}
    for line in output.splitlines():
        line = line.strip().removeprefix("(bootloader)").strip()
        match = re.fullmatch(r"((?:partition-size:)?[\w.-]+):\s*(\S+)", line)
        if match:
            result[match[1]] = match[2]
    return result


def plan(root, info, variables, mode, anti=None):
    slot = info["target_slot"]
    current = variables.get("current-slot")
    if current not in ("a", "b") or mode not in ("ksu", "stock", "keep"):
        raise ValueError("Unknown current slot or boot mode")
    for key, expected in (("product", "bixi"), ("unlocked", "yes"),
                          ("is-userspace", "no"), ("snapshot-update-status", "none")):
        if variables.get(key) != expected:
            raise ValueError(f"Expected {key}={expected}, got {variables.get(key)}")
    if variables.get("crc", "0") not in ("0", "no"):
        raise ValueError("Device requires Xiaomi CRC lists unavailable in an OTA")
    level = variables.get("security-patch-level")
    if level and level != "0" and date.fromisoformat(level) > date.fromisoformat(info["bixi"]["patch"]):
        raise ValueError("Device security patch is newer than the firmware")
    device_anti = int(variables.get("anti", "0"), 0)
    if device_anti and (anti is None or anti < device_anti):
        raise ValueError("Supply --anti-file from the matching official package; downgrade refused")
    if mode == "ksu" and not info.get("kernelsu"):
        raise ValueError("No compatible KernelSU image in this package")
    if mode == "keep" and current != slot:
        raise ValueError("Cannot retain a different slot's init_boot; select ksu")
    actions = []
    for part in ORDER:
        if part not in info["firmware"] and part not in SYSTEM:
            continue
        if part == "init_boot" and mode == "keep":
            continue
        target = part if part == "super" else f"{part}_{slot}"
        path = root / image(part, mode)
        size = int(variables.get("partition-size:" + target, "0"), 0)
        if part == "super":
            if size != info["super_size"]:
                raise ValueError("Physical super size mismatch")
        elif size < path.stat().st_size:
            raise ValueError(f"Missing or undersized partition: {target}")
        actions.append((target, path))
    return actions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--mode", choices=("ksu", "stock", "keep"))
    parser.add_argument("--anti-file", type=Path, help="Matching official images/anti_version.txt")
    parser.add_argument("--check", action="store_true", help="Preflight without writing")
    parser.add_argument("--verify-only", action="store_true", help="Verify local files only")
    parser.add_argument("--no-reboot", action="store_true")
    args = parser.parse_args()
    print("Verifying package...", flush=True)
    info = verify(ROOT)
    print("Base:", info["bixi"]["version"], "Port:", info["hongkong"]["version"])
    if args.verify_only:
        return
    fastboot = shutil.which("fastboot")
    if not fastboot:
        raise ValueError("Add Android Platform Tools to PATH")
    devices = subprocess.check_output([fastboot, "devices"], text=True, timeout=15)
    serials = [s.split()[0] for s in devices.splitlines() if s.strip().endswith("fastboot")]
    if args.serial:
        serials = [s for s in serials if s == args.serial]
    if len(serials) != 1:
        raise ValueError("Connect one bootloader fastboot device or specify --serial")

    def run(*command, timeout=30):
        result = subprocess.run([fastboot, "-s", serials[0], *command], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        if result.returncode or "FAILED" in result.stdout:
            raise RuntimeError(result.stdout)
        return result.stdout

    def inspect():
        variables = parse_vars(run("getvar", "all"))
        for key in ("product", "current-slot", "unlocked", "is-userspace", "snapshot-update-status",
                    "anti", "security-patch-level", "crc"):
            if key not in variables:
                try:
                    variables.update(parse_vars(run("getvar", key)))
                except RuntimeError as error:
                    if key not in ("anti", "security-patch-level", "crc") or not re.search(
                            r"unknown|not found|not supported|does not exist", str(error), re.I):
                        raise
        for part in (*info["firmware"], *SYSTEM):
            target = part if part == "super" else f"{part}_{info['target_slot']}"
            key = "partition-size:" + target
            if key not in variables:
                variables.update(parse_vars(run("getvar", key)))
        return variables

    variables = inspect()
    print("Device:", serials[0], "Slot:", variables.get("current-slot"), "->", info["target_slot"])
    for key in ("anti", "security-patch-level", "crc"):
        print(key, variables.get(key, "unreported"))
    mode = args.mode
    if mode is None:
        mode = "stock" if args.check else input("Select ksu, stock, or keep (same base and slot only): ").strip()
    anti = int(args.anti_file.read_text().strip()) if args.anti_file else None
    actions = plan(ROOT, info, variables, mode, anti)
    for target, path in actions:
        print(f"{target} <- {path.name}")
    if args.check:
        return
    print("Firmware and super will be replaced. Check rollback compatibility first.")
    if mode == "keep":
        if input("Confirm the base version used to patch this slot's init_boot: ").strip() != info["bixi"]["version"]:
            raise ValueError("Use ksu to install the target base patch instead")
    if input("Type FLASH to proceed: ").strip() != "FLASH":
        raise ValueError("Cancelled")
    latest = inspect()
    if latest.get("current-slot") != variables["current-slot"] or plan(ROOT, info, latest, mode, anti) != actions:
        raise ValueError("Device changed during confirmation")
    for target, path in actions:
        print("Flashing", target, flush=True)
        print(run("flash", target, str(path), timeout=3600))
    slot = info["target_slot"]
    run("set_active", slot)
    if parse_vars(run("getvar", "current-slot")).get("current-slot") != slot:
        raise ValueError("Slot activation failed; stay in fastboot")
    if not args.no_reboot:
        run("reboot")
    print("Flash complete")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError, EOFError) as error:
        sys.exit(f"Stopped: {error}")
