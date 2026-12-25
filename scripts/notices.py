import importlib.metadata as metadata
import sys
import json
import shutil
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir(exist_ok=True)
scripts = Path(__file__).resolve().parent
manifest = scripts / "bottles.json"
shutil.copy(manifest, out)
shutil.copy(scripts.parent / "frontend/LUCIDE-LICENSE.txt", out)
for key, detail in json.loads(manifest.read_text()).items():
    base = Path("keg") / key / detail["version"]
    for file in base.iterdir():
        if file.is_file() and file.name.upper().startswith(
            ("COPYING", "LICENSE", "NOTICE", "COPYRIGHT", "LICENCE")
        ):
            (out / key).mkdir(exist_ok=True)
            shutil.copy(file, out / key / file.name)
    formula = base / ".brew" / (key + ".rb")
    if formula.is_file():
        (out / key).mkdir(exist_ok=True)
        shutil.copy(formula, out / key)
py = []
for package in metadata.distributions():
    name = package.metadata["Name"]
    py.append(f"{name} {package.version}  https://pypi.org/project/{name}/{package.version}/")
    for file in package.files or ():
        if ".dist-info" in str(file) and (
            "/licenses/" in str(file) or file.name.startswith(("LICENSE", "COPYING", "NOTICE"))
        ):
            src = Path(package.locate_file(file))
            if src.is_file():
                dest = out / "Python" / name / Path(*file.parts[1:])
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
(out / "python-packages.txt").write_text("\n".join(sorted(py)))
license = Path(sys.base_prefix) / "lib" / ("python%d.%d" % sys.version_info[:2]) / "LICENSE.txt"
if license.exists():
    shutil.copyfile(license, out / "PYTHON-LICENSE.txt")
(out / "README.txt").write_text("""PacketEmu / local macOS development build
QEMU (GPLv2, see qemu/COPYING) runs as a separate executable. The build uses unmodified
Homebrew bottles with local install names and ad hoc signatures. Refer to bottles.json
for the exact binaries, checksums, upstream sources and licenses, and the bundled
formula files for build options. Copies of the build scripts are in the project.
Python runtime and library licenses are listed separately. System images and adb
are fetched directly by the end user from Google, subject to the Android SDK terms.
This local build does not contain Android system images, Android Emulator, APKs,
signing keys, packet captures or user data.
""")

shutil.copy(scripts / "musl-COPYRIGHT", out)
(out / "guest.txt").write_text(
    "peinit is built with Zig and musl. See musl-COPYRIGHT.\n"
    "Android SDK packages are downloaded separately from Google.\n"
    "https://developer.android.com/studio/terms\n"
    "Independent QEMU for Android 13 also downloads an ARM64-only ReDroid filesystem on demand.\n"
    "https://github.com/remote-android/redroid-doc\n"
    "https://hub.docker.com/r/redroid/redroid\n"
    "Layer sha256:7ae0e9111b77895cc932d126b75e9bf16af5f9bb881e3dae79163621e8b10cb3\n"
    "The application bundle does not include these guest system images.\n"
)
