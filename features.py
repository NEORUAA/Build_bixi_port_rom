"""Build a version-bound KernelSU companion for bixi."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET
import zipfile

import apps

PRODUCT = {
    "support_limit_QRCode_brightness": "true",
    "support_travel_comfort_solution": "true",
    "gallery_support_print": "true",
    "gallery_screenshots_version": "1",
}
CUST = {
    "support_ble_smart_accessory": "true",
    "support_ble_ota_service": "true",
    "support_pocket_musician": "true",
}


def merge(base, donor, keys, nested=False):
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.parse(base, parser).getroot()
    source = ET.parse(donor).getroot()
    target = root
    if nested:
        target = root.find("cust_feature")
        source = source.find("cust_feature")
    changes = []
    for name, value in keys.items():
        selector = f"./*[@name='{name}']"
        incoming = source.findall(selector)
        previous = target.findall(selector)
        tag = "bool" if value == "true" else "integer"
        if len(incoming) != 1 or incoming[0].tag != tag or incoming[0].text != value:
            continue
        if not previous:
            target.append(incoming[0])
        elif len(previous) == 1 and previous[0].tag == tag and previous[0].text in ("false", "0"):
            previous[0].text = value
        else:
            continue
        changes.append(name)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True), changes


def wps(root, temp):
    config = root / "config/wps.json"
    data = json.loads(config.read_text())
    plugin = data["plugin"]
    if plugin["id"] != "wps" or not isinstance(plugin["version"], int):
        raise ValueError("Unexpected WPS plugin")
    folder = root / "plugin/wps" / str(plugin["version"])
    container, = folder.glob("*.taiyi")
    with zipfile.ZipFile(container) as archive:
        entry, = json.loads(archive.read("taiyi_hash.json"))
        apk = archive.read(entry["name"])
        if hashlib.sha256(apk).hexdigest() != entry["hash"] or len(apk) != entry["size"]:
            raise ValueError("WPS plugin hash mismatch")
    with zipfile.ZipFile(io.BytesIO(apk)) as package:
        if any(n.startswith("lib/") for n in package.namelist()):
            raise ValueError("WPS plugin has native code")
    temp.write_bytes(apk)
    return plugin, container, apps.signer(temp)


def has_icon_model(root):
    for path in (root / "config").glob("icon_isr*.json"):
        config = json.loads(path.read_text())
        plugin = config.get("plugin", {})
        if config.get("disabled") or plugin.get("id") != "icon_isr":
            continue
        folder = root / "plugin/icon_isr" / str(plugin["version"])
        models = config.get("models", [])
        if models and any(folder.glob("*.taiyi")) and all(
            any((root / "model" / m["id"] / str(m["version"])).glob("*.model")) for m in models
        ):
            return True
    return False


def module(output, base, donor, info):
    base_id = info["bixi"]["version"]
    donor_id = info["hongkong"]["version"]
    files = {}
    mounts = {}
    checks = {}
    enabled = []
    ai = Path("mix/product/ai/taiyi")
    configs = [
        ("prod", "etc/device_features/bixi.xml", PRODUCT),
        ("mix", "product/etc/cust_features/device_features.xml", CUST),
    ]
    if has_icon_model(base / ai):
        configs.append(("mix", "product/etc/cust_features/cust_features.xml", {"support_ai_hd_icon": "true"}))
    for part, path, keys in configs:
        original = base / part / path
        incoming = donor / part / path.replace("bixi.xml", "hongkong.xml")
        if not original.exists() or not incoming.exists():
            continue
        xml, changes = merge(original, incoming, keys, part == "mix")
        if changes:
            enabled.extend(changes)
            target = "/product/" + path if part == "prod" else "/" + path
            files[path] = xml
            checks[target] = apps.sha(original)
            mounts[target] = path
    if all((root / ai / "config/wps.json").exists() for root in (base, donor)):
        with tempfile.TemporaryDirectory() as temp:
            old, original, cert = wps(base / ai, Path(temp) / "old.apk")
            new, incoming, other = wps(donor / ai, Path(temp) / "new.apk")
        if new["version"] > old["version"] and cert == other and old["entry"] == new["entry"]:
            enabled.append(f"wps-v{new['version']}")
            config = "config/wps.json"
            files[config] = (donor / ai / config).read_bytes()
            files[str(incoming.relative_to(donor / ai))] = incoming.read_bytes()
            files[str(original.relative_to(base / ai))] = original.read_bytes()
            # Both mi_ext mount points share a propagation group on bixi.
            path = "/mi_ext/product/ai/taiyi/"
            checks[path + config] = apps.sha(base / ai / config)
            checks[path + str(original.relative_to(base / ai))] = apps.sha(original)
            mounts[path + "plugin/wps"] = "plugin/wps"
            mounts[path + config] = config
    lines = [
        "#!/system/bin/sh",
        'cd "${0%/*}" || exit 1',
        "umask 022",
        "rm -f active",
        '[ "$(getprop ro.product.device)" = bixi ] || exit 0',
        f'[ "$(getprop ro.product.build.version.incremental)" = "{base_id}" ] || exit 0',
        f'[ "$(getprop ro.mi.os.version.incremental)" = "{donor_id}" ] || exit 0',
        "sha256sum -c originals.sha256 >/dev/null || exit 0",
        "mounted=''",
        "while read -r file target; do",
        '    if ! mount -o bind "$PWD/files/$file" "$target"; then',
        '        for path in $mounted; do umount "$path"; done',
        "        exit 1",
        "    fi",
        '    mounted="$target $mounted"',
        "done < mounts",
        "touch active",
    ]
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("module.prop", f"""id=bixi_port_features
name=Bixi HyperOS Features
version={donor_id}
versionCode={info['hongkong']['timestamp']}
author=NEORUAA
description={base_id} + {donor_id} | {', '.join(enabled)}
""")
        archive.writestr("skip_mount", "")
        archive.writestr("post-fs-data.sh", "\n".join(lines) + "\n")
        archive.writestr("customize.sh", "set_perm_recursive \"$MODPATH/files\" 0 0 0755 0644 u:object_r:system_file:s0\n")
        archive.writestr("originals.sha256", "".join(f"{h}  {p}\n" for p, h in checks.items()))
        archive.writestr("mounts", "".join(f"{file} {p}\n" for p, file in mounts.items()))
        for path, data in files.items():
            archive.writestr("files/" + path, data)
    print("Features:", enabled)
