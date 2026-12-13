#!/bin/bash
# Cross-build the Windows installer on macOS from a clean staging directory.
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]
then
    python3.12 -m venv .venv
fi
python=.venv/bin/python
"$python" -m pip install 'Pillow==13.0.0' 'resvg-py==0.5.0' packaging
"$python" -B weights.py
mkdir -p .cache build
if [[ -e build/windows-payload ]]
then
    previous=$(mktemp -d .cache/previous-windows.XXXXXXXX)
    mv build/windows-payload "$previous/"
    echo "Previous build retained in $previous/"
fi
"$python" -B Windows/build_runtime.py
"$python" -B Windows/compile_host.py
engine=build/windows-payload/engine
mkdir -p "$engine/ui" "$engine/models" "$engine/sample"
cp weights.py transcribe.py rhythm.py server.py exports.py projects.py score.py score_map.py "$engine/"
cp ui/index.html ui/app.js ui/style.css "$engine/ui/"
cp models/5c90dfd2-34c22ccb.th models/nmp.onnx models/BasicPitch-LICENSE models/BasicPitch-NOTICE "$engine/models/"
cp sample/score.json sample/all.wav "$engine/sample/"
for track in vocals piano guitar other bass drums
do
    if [[ -f "sample/$track.wav" ]]
    then
        cp "sample/$track.wav" "$engine/sample/"
    fi
done
"$python" -B Windows/make_installer.py
