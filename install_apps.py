"""Install newer signed application updates from a bixi port companion ZIP."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile


def install(serial, archive, apply):
    adb = ["adb", "-s", serial]

    def shell(*args):
        return subprocess.check_output([*adb, "shell", *args], text=True).strip()

    info = json.loads(archive.read("apps.json"))
    for key, expected in info["device"].items():
        if shell("getprop", key) != expected:
            raise ValueError(f"Device mismatch: {key}")

    def installed():
        output = shell("pm", "list", "packages", "-e", "--show-versioncode", "--user", "0")
        return {name: int(code) for name, code in re.findall(r"package:(\S+) versionCode:(\d+)", output)}

    live = installed()
    pending = []
    for app in info["apps"]:
        name = app["package"]
        if name in live and live[name] < app["code"]:
            print(f"{name}: {live[name]} -> {app['code']}", flush=True)
            pending.append(app)
    if not apply or not pending:
        return
    with tempfile.TemporaryDirectory() as temp:
        paths = []
        for i, app in enumerate(pending):
            data = archive.read("apps/" + app["package"] + ".apk")
            if hashlib.sha256(data).hexdigest() != app["sha256"]:
                raise ValueError(app["package"])
            path = Path(temp) / f"{i}.apk"
            path.write_bytes(data)
            paths.append(path)
        command = "install" if len(paths) == 1 else "install-multi-package"
        subprocess.run([*adb, command, "-r", "--user", "0", *paths], check=True)
    after = installed()
    for app in pending:
        if after.get(app["package"], 0) < app["code"]:
            raise ValueError(f"Update failed: {app['package']}")
    print(f"Verified {len(pending)} updates")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("zip", type=Path)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with zipfile.ZipFile(args.zip) as archive:
        install(args.serial, archive, args.apply)
