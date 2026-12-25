from pathlib import Path
import sys
import subprocess
import re
import shutil
import json
import hashlib
import concurrent.futures

keg = Path("keg")
dest = Path(sys.argv[1])
dest.mkdir(exist_ok=True)
seen = set()
miss = set()


def build(lib, relative, name=None):
    path = next((keg / lib).glob("*/" + relative), None)
    if not path:
        print("missing", lib, relative)
        miss.add(lib)
        return
    name = name or path.name
    if name in seen:
        return
    seen.add(name)
    target = dest / name
    shutil.copy(path, target)
    target.chmod(0o755)
    commands = ["install_name_tool"]
    if name.endswith(".dylib"):
        commands += ["-id", "@loader_path/" + name]
    for line in subprocess.check_output(["otool", "-L", target], text=True).splitlines()[1:]:
        orig = line.split(" (compatibility")[0].strip()
        if orig.startswith(("/usr/lib/", "/System/", "@rpath", "@loader_path")):
            continue
        match = re.match(r"(?:@@HOMEBREW_PREFIX@@|/opt/homebrew)/opt/(.*?)/(.*)", orig) or re.match(
            r"@@HOMEBREW_CELLAR@@/([^/]+)/[^/]+/(.*)", orig
        )
        if not match:
            raise RuntimeError("Unknown dependency " + orig)
        key, dep = match.groups()
        if Path(dep).name == name:
            continue
        build(key, dep)
        commands += ["-change", orig, "@loader_path/" + Path(dep).name]
    if len(commands) > 1:
        subprocess.run(commands + [target], stderr=subprocess.DEVNULL, check=True)
    sign = ["codesign", "-s", "-", "--force"]
    if name == "qemu-system-aarch64":
        sign.extend(["--entitlements", Path(__file__).resolve().parents[1] / "native/Hypervisor.plist"])
    subprocess.run(sign + [target], stderr=subprocess.DEVNULL, check=True)


manifest = json.loads(Path(__file__).with_name("bottles.json").read_text())


def download(key):
    meta = manifest[key]
    archive = keg / (key + ".tgz")
    if not archive.exists():
        subprocess.run(
            [
                "curl",
                "-fsSL",
                "--retry",
                "3",
                "--max-time",
                "400",
                "-H",
                # Public Homebrew bottles use the anonymous GHCR header.
                "Authorization: Bearer QQ==",
                meta["url"],
                "-o",
                str(archive),
            ],
            check=True,
        )
    with archive.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != meta["sha256"]:
            archive.unlink()
            raise RuntimeError("Invalid bottle checksum " + key)
    if not (keg / key / meta["version"]).exists():
        subprocess.run(["tar", "-xzf", str(archive), "-C", str(keg)], check=True)


keg.mkdir(exist_ok=True)
with concurrent.futures.ThreadPoolExecutor(5) as pool:
    list(pool.map(download, manifest))
for name in ("qemu-system-arm", "qemu-system-aarch64"):
    build("qemu", "bin/" + name)
build("dtc", "bin/dtc")
for name in ("mke2fs", "e2fsck", "resize2fs", "debugfs"):
    build("e2fsprogs", "sbin/" + name)
if miss:
    raise RuntimeError("Missing dependencies " + str(miss))
