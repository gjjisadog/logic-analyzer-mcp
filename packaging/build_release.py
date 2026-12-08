"""Build a self-contained, relocatable archive using Python 3.12 and PyInstaller."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True)


def copy_licenses(destination: Path):
    destination.mkdir()
    for dist in importlib.metadata.distributions():
        name = dist.metadata.get("Name", "unknown")
        for file in dist.files or []:
            if any(word in file.name.lower() for word in ("license", "copying", "copyright")):
                source = Path(dist.locate_file(file))
                if not source.is_file():
                    continue
                target = destination / name / str(file).replace("..", "_")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    for candidate in (Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE.txt"):
        if candidate.is_file():
            shutil.copy2(candidate, destination / "Python-LICENSE.txt")
            break
    else:
        raise RuntimeError("Cannot locate Python's redistribution license")
    if sys.platform == "darwin":
        prefix = subprocess.check_output(["brew", "--prefix", "libusb"], text=True).strip()
        shutil.copy2(Path(prefix) / "COPYING", destination / "libusb-COPYING")
        for formula, names in (("glib", ("LGPL-2.1-or-later.txt", "COPYING")),
                               ("pcre2", ("LICENCE.md", "LICENCE", "COPYING")),
                               ("gettext", ("COPYING", "COPYING.LIB"))):
            prefix = Path(subprocess.check_output(["brew", "--prefix", formula], text=True).strip())
            for name in names:
                if (prefix / name).is_file():
                    shutil.copy2(prefix / name, destination / f"{formula}-{name}")
    elif sys.platform == "win32":
        base = Path(os.environ.get("SLOGIC_MINGW_BIN", "C:/msys64/ucrt64/bin")).parent / "share" / "licenses"
        for name in ("libusb", "winpthreads", "gcc-libs", "glib2", "gettext-runtime", "libiconv", "pcre2", "zlib"):
            if (base / name).is_dir():
                shutil.copytree(base / name, destination / name, dirs_exist_ok=True)
    else:
        for package in ("libusb-1.0-0", "libglib2.0-0", "libpcre2-8-0", "zlib1g"):
            shutil.copy2(Path("/usr/share/doc") / package / "copyright", destination / f"{package}-copyright")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", required=True, choices=("windows-x64", "linux-x64", "macos-arm64", "macos-x64"))
    parser.add_argument("--native", type=Path, required=True)
    args = parser.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    machine = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}[platform.machine().lower()]
    system = {"win32": "windows", "darwin": "macos", "linux": "linux"}[sys.platform]
    if args.platform != f"{system}-{machine}":
        raise RuntimeError(f"Wrong build platform: {sys.platform}/{platform.machine()}")
    native = args.native.resolve()
    if not native.is_file():
        raise FileNotFoundError(native)
    package_name = f"SLogic16U3-MCP-{args.platform}-v{version}"
    staging = ROOT / "build" / "release-stage" / package_name
    if staging.exists():
        shutil.rmtree(staging)
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--console",
               "--name", "slogic-mcp", "--distpath", str(ROOT / "dist" / "bundle"),
               "--workpath", str(ROOT / "build" / "pyinstaller"),
               "--specpath", str(ROOT / "build" / "pyinstaller"), "--paths", str(ROOT),
               "--collect-submodules", "mcp.server.mcpserver", "--collect-all", "mcp_types",
               "--recursive-copy-metadata", "mcp", "--copy-metadata", "numpy",
               "--add-binary", f"{native}:slogic_mcp/bin",
               "--add-data", f"{ROOT / 'third_party' / 'dsview' / 'res'}:slogic_mcp/bin/dslogic-res"]
    if sys.platform == "win32":
        mingw = Path(os.environ.get("SLOGIC_MINGW_BIN", "C:/msys64/ucrt64/bin"))
        for name in ("libusb-1.0.dll", "libwinpthread-1.dll", "libgcc_s_seh-1.dll", "libstdc++-6.dll",
                     "libglib-2.0-0.dll", "libintl-8.dll", "libiconv-2.dll", "libpcre2-8-0.dll", "zlib1.dll"):
            dll = mingw / name
            if not dll.is_file():
                raise FileNotFoundError(dll)
            command += ["--add-binary", f"{dll}:slogic_mcp/bin"]
    run(*command, ROOT / "packaging" / "entry.py")
    shutil.copytree(ROOT / "dist" / "bundle" / "slogic-mcp", staging, symlinks=True)
    for name in ("LICENSE", "THIRD_PARTY.md"):
        shutil.copy2(ROOT / name, staging / name)
    shutil.copy2(ROOT / "packaging" / "README-OFFLINE.txt", staging)
    for source in (ROOT / "packaging" / "templates").iterdir():
        if (source.suffix == ".sh") != (sys.platform != "win32"):
            continue
        shutil.copy2(source, staging / source.name)
        if source.suffix == ".sh":
            (staging / source.name).chmod(0o755)
    copy_licenses(staging / "licenses")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT))
    manifest = {"product": "Logic Analyzer MCP", "source_dirty": dirty, "version": version, "platform": args.platform,
                "source_commit": commit, "python": platform.python_version(), "offline": True,
                "dependencies": {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()}}
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (staging / "SOURCE.txt").write_text(
        ("Local development build based on " if dirty else "Corresponding source: ")
        + f"https://github.com/gjjisadog/logic-analyzer-mcp/tree/{commit}\n"
        "Includes the native adapter, vendored GPL core, Python analysis, packaging scripts and build instructions.\n"
        "Python and package versions are recorded in manifest.json; licenses are in licenses/.\n", encoding="utf-8")
    release = ROOT / "dist" / "release"
    release.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        shutil.make_archive(str(release / package_name), "zip", staging.parent, staging.name)
        iscc = Path("C:/Program Files (x86)/Inno Setup 6/ISCC.exe")
        run(iscc, f"/DPackageDir={staging}", f"/DOutputDir={release}", f"/DAppVersion={version}",
            ROOT / "packaging" / "windows-installer.iss")
    else:
        with tarfile.open(release / f"{package_name}.tar.gz", "w:gz") as archive:
            archive.add(staging, arcname=staging.name)
    print(f"Built {package_name}")


if __name__ == "__main__":
    main()
