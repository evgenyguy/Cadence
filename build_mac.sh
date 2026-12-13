#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

bundle="${1:-Cadence.app}"
if [[ $# -gt 1 || "$bundle" != *.app || "$bundle" == -* || -L "$bundle" ]]
then
    echo "Usage: bash build_mac.sh [path/to/Cadence.app]" >&2
    exit 1
fi
if [[ -e "$bundle" && "$(plutil -extract CFBundleIdentifier raw -o - "$bundle/Contents/Info.plist" 2>/dev/null || true)" != org.cadence.LocalStudio ]]
then
    echo "The selected output already exists and is not a Cadence app." >&2
    exit 1
fi
mkdir -p .cache "$(dirname "$bundle")"
if [[ ! -x .venv/bin/python ]]
then
    python3.12 -m venv .venv
fi

# A previous app can supply its relocatable runtime even after cache cleanup.
# Compare pinned versions instead of timestamps, which change across checkouts.
matching_runtime() {
    local root="$1"
    [[ -x "$root/bin/python3" && -f "$root/cadence-runtime.txt" ]] || return 1
    .venv/bin/python -I -B - "$root" <<'PY'
from importlib.metadata import distributions
from pathlib import Path
import re
import sys

def normalize(text):
    return re.sub(r"[-_.]+", "-", text.strip().lower())

root = Path(sys.argv[1])
manifest = (root / "cadence-runtime.txt").read_text().splitlines()
if not manifest or not re.match(r"CPython cpython-3\.12\.\d+-macos-aarch64-none build ", manifest[0]):
    sys.exit(1)
pins = {normalize(line) for line in Path("requirements.txt").read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")}
declared = {normalize(line) for line in manifest[1:]}
site = root / "lib/python3.12/site-packages"
installed = {normalize(f"{p.name}=={p.version}") for p in distributions(path=[str(site)])}
sys.exit(0 if pins <= declared <= installed else 1)
PY
}

runtime=.cache/runtime
if ! matching_runtime "$runtime"
then
    runtime=Cadence.app/Contents/Resources/runtime
    if ! matching_runtime "$runtime"
    then
        runtime="$bundle/Contents/Resources/runtime"
        if ! matching_runtime "$runtime"
        then
            .venv/bin/python -m pip install -r requirements.txt
            ./bundle_runtime.sh
            runtime=.cache/runtime
        fi
    fi
fi
.venv/bin/python -B weights.py

# Build privately in a fresh directory. No stale engine files or user projects
# are copied from earlier builds. Install only after code signing succeeds.
stage=$(mktemp -d .cache/build-mac.XXXXXXXX)
app="$stage/Cadence.app/Contents"
res="$app/Resources"
engine="$res/engine"
mkdir -p "$app/MacOS" "$engine/ui" "$engine/models" "$engine/sample"
swiftc -O -module-cache-path .cache/SwiftModules -file-prefix-map "$PWD"=. -debug-prefix-map "$PWD"=. \
    -target arm64-apple-macosx14.0 main.swift Capture.swift -o "$app/MacOS/Cadence"
cp -RX "$runtime" "$res/"
python="$res/runtime/bin/python3"
if [[ ! -f sample/score.json ]]
then
    "$python" -E -s -B sample_score.py
fi
"$python" -I -B icon.py
cp -X Info.plist "$app/"
cp -X .cache/Cadence.icns "$res/"
cp -X weights.py transcribe.py rhythm.py server.py exports.py projects.py score.py score_map.py "$engine/"
cp -X ui/index.html ui/app.js ui/style.css "$engine/ui/"
cp -X models/5c90dfd2-34c22ccb.th models/nmp.onnx models/BasicPitch-LICENSE models/BasicPitch-NOTICE "$engine/models/"
cp -X sample/score.json sample/all.wav "$engine/sample/"
for track in vocals piano guitar other bass drums
do
    if [[ -f "sample/$track.wav" ]]
    then
        cp -X "sample/$track.wav" "$engine/sample/"
    fi
done
codesign --force --sign - --timestamp=none "$stage/Cadence.app"
codesign --verify --strict --verbose=2 "$stage/Cadence.app"

if [[ -e "$bundle" ]]
then
    previous=$(mktemp -d .cache/previous-app.XXXXXXXX)
    mv "$bundle" "$previous/Cadence.app"
    echo "Previous build retained in $previous/"
fi
if ! mv "$stage/Cadence.app" "$bundle"
then
    if [[ -n "${previous:-}" && ! -e "$bundle" ]]
    then
        mv "$previous/Cadence.app" "$bundle"
    fi
    exit 1
fi
rmdir "$stage"
echo "Built $bundle"
