#!/usr/bin/env bash
# Build "TankerWatch Setup.exe" on Linux. Needs: gcc-mingw-w64-x86-64, libz-mingw-w64-dev, uv, curl, unzip, python3.
# Usage: packaging/windows/build.sh [build folder]
# Only files tracked by git are packed, so config.yaml, keys and data/ can never end up in the installer.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd); B=${1:-$ROOT/dist/windows}; PYV=3.13.17; VER=$(sed -n 's/^__version__ *= *"\(.*\)"/\1/p' "$ROOT/tankerwatch/__init__.py"); VER=${VER:-1.0}
rm -rf "$B/stage" "$B/nu"; mkdir -p "$B/stage/python" "$B/nu"
# the official python.org build for Windows, from the Python team's NuGet package
[ -f "$B/python-$PYV.nupkg" ] || curl -fsSL -o "$B/python-$PYV.nupkg" "https://api.nuget.org/v3-flatcontainer/python/$PYV/python.$PYV.nupkg"
unzip -qo "$B/python-$PYV.nupkg" 'tools/*' -d "$B/nu"; cp -r "$B/nu/tools/." "$B/stage/python/"
P=$B/stage/python; rm -rf "$P"/{include,libs,Lib/test,Lib/idlelib,Lib/ensurepip,Lib/tkinter,Lib/site-packages}; mkdir -p "$P/Lib/site-packages"
uv pip install -q --python-platform x86_64-pc-windows-msvc --python-version 3.13 --target "$P/Lib/site-packages" --link-mode copy -r "$HERE/requirements-windows.txt"
find "$P" -name '__pycache__' -prune -exec rm -rf {} +; rm -rf "$P"/Lib/site-packages/{bin,pandas/tests,numpy/tests}
git -C "$ROOT" ls-files -z app.py config.example.yaml LICENSE README.md tankerwatch web docs | (cd "$ROOT" && xargs -0 cp --parents -t "$(mkdir -p "$B/stage/app"; echo "$B/stage/app")")
W=x86_64-w64-mingw32
cd "$HERE"
$W-windres -DVER="\\\"$VER\\\"" -DDESC="\\\"TankerWatch\\\"" setup.rc "$B/app.o"
$W-gcc -O2 -Wall -Wno-misleading-indentation -s -static -municode -mwindows launcher.c "$B/app.o" -o "$B/stage/TankerWatch.exe" -lole32 -luuid -lshell32
python3 - "$B" <<'PY'
import gzip, pathlib, struct, sys
b = pathlib.Path(sys.argv[1]); s = b / "stage"; n = 0
with gzip.GzipFile(b / "payload.gz", "wb", 9, mtime=0) as z:
    for f in sorted((p for p in s.rglob("*") if p.is_file()), key=lambda p: (p.name == "TankerWatch.exe", str(p))):  # the exe goes last
        name = str(f.relative_to(s)).replace("/", "\\").encode(); data = f.read_bytes(); n += 1
        z.write(struct.pack("<H", len(name)) + name + struct.pack("<I", len(data)) + data)
    z.write(struct.pack("<H", 0))
print(n, "files packed")
PY
$W-windres -DPAYLOAD="\\\"$B/payload.gz\\\"" -DVER="\\\"$VER\\\"" -DDESC="\\\"TankerWatch Setup\\\"" setup.rc "$B/setup.o"
$W-gcc -O2 -Wall -Wno-misleading-indentation -s -static -mwindows -DVER="L\"$VER\"" setup.c "$B/setup.o" -o "$B/TankerWatch Setup.exe" -lgdi32 -lole32 -luuid -lz -lshell32
ls -la "$B/TankerWatch Setup.exe"
