#!/bin/bash
# Assemble the private arm64 interpreter from a pinned python-build-standalone
# release and the installed wheels that satisfy the application's requirements.
set -euo pipefail
cd "$(dirname "$0")"
if [[ "$(uname -sm)" != "Darwin arm64" || ! -x .venv/bin/python ]]
then
    echo "Use an Apple silicon Mac and set up the project's .venv first." >&2
    exit 1
fi
mkdir -p .cache
uv=.cache/runtime-tools/bin/uv
if [[ ! -x "$uv" ]]
then
    .venv/bin/python -B -s -m pip install --no-cache-dir --no-compile \
        --disable-pip-version-check --target .cache/runtime-tools 'uv==0.13.15'
fi
version=cpython-3.12.16-macos-aarch64-none
"$uv" python install --no-config --no-cache --no-bin --install-dir .cache/runtime-python "$version"

.venv/bin/python -B -s - ".cache/runtime-python/$version" <<'PY'
from importlib.metadata import distribution
from pathlib import Path
from packaging.requirements import Requirement
from tempfile import TemporaryDirectory
import os
import platform
import shutil
import subprocess
import sys

if sys.version_info[:2] != (3, 12) or platform.machine() != 'arm64':
    sys.exit('Build the project .venv for Apple silicon with Python 3.12.')
source = Path(sys.argv[1]).resolve(strict=True)
venv = Path('.venv/lib/python3.12/site-packages').resolve(strict=True)
destination = Path('.cache/runtime')
if destination.is_symlink() or (destination.exists() and not (destination / 'cadence-runtime.txt').is_file()):
    sys.exit('Cannot replace an unrecognized .cache/runtime directory.')

# Visit wheel metadata instead of copying the entire development environment.
queue = [line.strip() for line in Path('requirements.txt').read_text().splitlines()
         if line.strip() and not line.lstrip().startswith('#')]
selected = {}
while queue:
    req = Requirement(queue.pop())
    if req.marker and not req.marker.evaluate():
        continue
    package = distribution(req.name)
    if package.version not in req.specifier:
        sys.exit(f'Installed version does not satisfy {req}. Update the project environment.')
    if package.name in selected:
        continue
    selected[package.name] = package
    queue.extend(package.requires or ())

with TemporaryDirectory(prefix='runtime-build-', dir='.cache') as staging:
    root = Path(staging) / 'Cadence Runtime'
    (root / 'bin').mkdir(parents=True)
    # The standalone interpreter is statically linked with libpython.
    shutil.copy2(source / 'bin/python3.12', root / 'bin/python3')
    stdlib = root / 'lib/python3.12'
    shutil.copytree(source / 'lib/python3.12', stdlib, ignore=shutil.ignore_patterns(
        '__pycache__', '*.pyc', 'site-packages', 'config-3.12-darwin', 'ensurepip',
        'idlelib', 'tkinter', 'turtledemo', '_tkinter.*.so'))
    # uv expands the installation prefix in sysconfig when installing CPython.
    # Resolve that prefix relative to the running interpreter after relocation.
    config = stdlib / '_sysconfigdata__darwin_darwin.py'
    values = config.read_text().replace(str(source), '{cadence_prefix}')
    config.write_text(values + '''
import sys
build_time_vars = {
    key: value.replace("{cadence_prefix}", sys.base_prefix) if isinstance(value, str) else value
    for key, value in build_time_vars.items()
}
''')
    site = stdlib / 'site-packages'
    manifest = [f'CPython {source.name} build {(source / "BUILD").read_text().strip()}']
    for name, package in sorted(selected.items()):
        manifest.append(f'{name}=={package.version}')
        if not package.files:
            sys.exit(f'No file manifest for {name}.')
        for entry in package.files:
            if entry.is_absolute() or '..' in entry.parts or '__pycache__' in entry.parts or entry.suffix == '.pyc':
                continue
            original = Path(package.locate_file(entry)).resolve(strict=True)
            if not original.is_relative_to(venv):
                sys.exit(f'Wheel file outside project environment: {entry}')
            output = site / entry
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, output)
    (root / 'cadence-runtime.txt').write_text('\n'.join(manifest) + '\n')
    assert not any(p.is_symlink() for p in root.rglob('*'))
    subprocess.run([root / 'bin/python3', '-I', '-B', '-c', '''
from pathlib import Path
import sys
import sysconfig
import imageio_ffmpeg
import scipy.signal
import soundfile
import torch
import verovio
import onnxruntime
import reportlab
import resvg_py
prefix = Path(sys.executable).resolve().parents[1]
assert Path(sys.prefix) == prefix
assert Path(sysconfig.get_config_var('prefix')) == prefix
assert all(Path(entry).is_relative_to(prefix) for entry in sys.path)
assert Path(imageio_ffmpeg.get_ffmpeg_exe()).is_relative_to(prefix)
'''], check=True)
    old = Path(staging) / 'previous'
    if destination.exists():
        destination.rename(old)
    try:
        root.rename(destination)
    except BaseException:
        if old.exists():
            old.rename(destination)
        raise
    print(f'Built {destination} with {len(selected)} runtime packages.')
PY
