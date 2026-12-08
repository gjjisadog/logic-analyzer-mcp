"""Find and stage the UCRT64 DLLs used by the native Windows executable."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def runtime_dlls(native: Path) -> list[Path]:
    mingw = Path(os.environ.get("SLOGIC_MINGW_BIN", "C:/msys64/ucrt64/bin"))
    dlls: dict[str, Path] = {}
    pending = [native]
    while pending:
        imports = subprocess.check_output([mingw / "objdump.exe", "-p", pending.pop()], text=True)
        for name in re.findall(r"^\s*DLL Name: (.+)$", imports, re.MULTILINE):
            key = name.lower()
            dll = mingw / name
            if key not in dlls and dll.is_file():
                dlls[key] = dll
                pending.append(dll)
    return sorted(dlls.values())


if __name__ == "__main__":
    native = Path(sys.argv[1]).resolve()
    for dll in runtime_dlls(native):
        shutil.copy2(dll, native.parent / dll.name)
        print(dll.name)
