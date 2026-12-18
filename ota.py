from datetime import date
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile

SIGNER = "d45f076fe23a1a5b7f486e3ff41547a2023dbfe1fe73353b1e48ebdfed72cc6f"


def verify_signature(ota, temp):
    # SignApk stores a detached CMS signature in the ZIP comment.
    signature = temp / "signature.der"
    signer = temp / "signer.pem"
    digest = hashlib.sha256()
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
                digest.update(chunk)
                process.stdin.write(chunk)
                remaining -= len(chunk)
            process.stdin.close()
            if process.wait():
                raise ValueError("OTA signature verification failed")
        digest.update(source.read())
    der = subprocess.check_output(["openssl", "x509", "-in", signer, "-outform", "DER"])
    if signer.read_bytes().count(b"BEGIN CERTIFICATE") != 1 or hashlib.sha256(der).hexdigest() != SIGNER:
        raise ValueError("OTA signer differs from the trusted Xiaomi certificate")
    return digest.hexdigest()


def metadata(ota, device):
    with zipfile.ZipFile(ota) as archive:
        lines = archive.read("META-INF/com/android/metadata").decode().splitlines()
        meta = dict(line.split("=", 1) for line in lines)
        if meta["pre-device"] != device or not meta["post-build"].startswith(f"Xiaomi/{device}/{device}:"):
            raise ValueError(f"Expected {device} OTA: {ota}")
        if meta["ota-type"] != "AB" or "pre-build" in meta or "pre-build-incremental" in meta:
            raise ValueError("Expected a full A/B OTA")
        for flag in ("ota-wipe", "ota-downgrade", "spl-downgrade"):
            if flag in meta:
                raise ValueError(f"Unsafe OTA flag: {flag}")
        return {
            "device": device,
            "build": meta["post-build-incremental"],
            "sdk": int(meta["post-sdk-level"]),
            "patch": date.fromisoformat(meta["post-security-patch-level"]).isoformat(),
            "timestamp": int(meta["post-timestamp"]),
        }


def extract(ota, folder, parts):
    folder.mkdir()
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        checksum = verify_signature(ota, Path(temp))
    subprocess.run(["payload-dumper-go", "-q", "-p", ",".join(parts),
                    "-o", folder, ota], check=True)
    for part in parts:
        if not (folder / f"{part}.img").stat().st_size:
            raise ValueError(f"Empty {part} image")
    return checksum


def rollback(folder, name):
    with (folder / f"{name}.img").open("rb") as stream:
        if name == "boot":
            stream.seek(-64, 2)
            footer = stream.read(64)
            if footer[:4] != b"AVBf":
                raise ValueError("Missing boot AVB footer")
            stream.seek(struct.unpack_from(">Q", footer, 20)[0])
        header = stream.read(256)
        if header[:4] != b"AVB0":
            raise ValueError(f"Invalid AVB header: {name}")
        return struct.unpack_from(">Q", header, 112)[0]
