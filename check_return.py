"""Read-only screening of a prospective full bixi OTA for return from this port."""
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

SIGNER = "d45f076fe23a1a5b7f486e3ff41547a2023dbfe1fe73353b1e48ebdfed72cc6f"


def verify_signature(ota, temp):
    # SignApk stores a detached CMS signature in the ZIP comment.
    signature = temp / "signature.der"
    signer = temp / "signer.pem"
    with ota.open("rb") as source:
        source.seek(-6, 2)
        distance, marker, comment = struct.unpack("<HHH", source.read(6))
        if marker != 0xffff or not 6 < distance <= comment:
            raise ValueError("Invalid OTA signature footer")
        source.seek(-distance, 2)
        signature.write_bytes(source.read(distance - 6))
        remaining = source.seek(-comment - 2, 2)
        source.seek(0)
        args = ["openssl", "cms", "-verify", "-binary", "-inform", "DER", "-noverify",
                "-in", signature, "-content", "/dev/stdin", "-signer", signer, "-out", "/dev/null"]
        with subprocess.Popen(args, stdin=subprocess.PIPE) as process:
            while remaining:
                chunk = source.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError("Truncated OTA")
                process.stdin.write(chunk)
                remaining -= len(chunk)
            process.stdin.close()
            if process.wait():
                raise ValueError("OTA signature verification failed")
    der = subprocess.check_output(["openssl", "x509", "-in", signer, "-outform", "DER"])
    if signer.read_bytes().count(b"BEGIN CERTIFICATE") != 1 or hashlib.sha256(der).hexdigest() != SIGNER:
        raise ValueError("OTA signer differs from the pinned bixi release")


def check(ota):
    with zipfile.ZipFile(ota) as archive:
        lines = archive.read("META-INF/com/android/metadata").decode().splitlines()
        meta = dict(line.split("=", 1) for line in lines)
        if meta["pre-device"] != "bixi" or not meta["post-build"].startswith("Xiaomi/bixi/bixi:"):
            raise ValueError("Expected bixi")
        if meta["ota-type"] != "AB" or "pre-build" in meta or "pre-build-incremental" in meta:
            raise ValueError("Expected a full A/B OTA")
        for flag in ("ota-wipe", "ota-downgrade", "spl-downgrade"):
            if flag in meta:
                raise ValueError(f"Unsafe OTA flag: {flag}")
        if int(meta["post-sdk-level"]) < 37 or meta["post-security-patch-level"] < "2026-12-01":
            raise ValueError("Android or security patch downgrade")
        if int(meta["post-timestamp"]) <= 1797091199:
            raise ValueError("Build must be newer than the donor")
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)
        verify_signature(ota, temp)
        subprocess.run(["payload-dumper-go", "-q", "-p", "vbmeta_system,boot,init_boot",
                        "-o", temp, ota], check=True)
        for name, minimum in (("vbmeta_system", 1796083200), ("boot", 1790812800)):
            with (temp / (name + ".img")).open("rb") as stream:
                if name == "boot":
                    stream.seek(-64, 2)
                    footer = stream.read(64)
                    if footer[:4] != b"AVBf":
                        raise ValueError("Missing boot AVB footer")
                    stream.seek(struct.unpack_from(">Q", footer, 20)[0])
                header = stream.read(256)
                if header[:4] != b"AVB0" or struct.unpack_from(">Q", header, 112)[0] < minimum:
                    raise ValueError(f"Invalid AVB header or lower rollback index: {name}")
        if not (temp / "init_boot.img").is_file():
            raise ValueError("Missing init_boot")
    print("OTA metadata, signer and boot/system rollback checks passed.")
    print("Device acceptance, encrypted data migration and KernelSU still require testing.")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
