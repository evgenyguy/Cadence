"""Build the per-user Windows installer. Use --smoke-test for a dummy payload."""
import argparse
from hashlib import sha256
import io
import os
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image
import resvg_py


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".cache/winhost"
NSIS = TOOLS / "makensis/3.13"
REQUIRED = ("Cadence.exe", "Cadence.exe.config", "NAudio.Core.dll", "NAudio.Wasapi.dll",
            "WebView2Loader.dll", "Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll",
            "runtime/python.exe", "engine/server.py", "engine/ui/index.html", "engine/models/nmp.onnx")
WEBVIEW = TOOLS / "MicrosoftEdgeWebview2Setup.exe"
WEBVIEW_HASH = "aa0d34bc63ae42c4f6164c2ee6ecfdf573004a2d073234ef23394a8d8ada2577"


def prerequisites():
    TOOLS.mkdir(parents=True, exist_ok=True)
    compiler = NSIS / "bin/makensis"
    env = os.environ.copy()
    if compiler.exists():
        env["NSISDIR"] = str(NSIS / "share/nsis")
    else:
        compiler = shutil.which("makensis")
        if not compiler:
            raise RuntimeError("Install NSIS 3 with makensis on PATH.")
    if not WEBVIEW.exists():
        subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(WEBVIEW),
                        "https://go.microsoft.com/fwlink/p/?LinkId=2124703"], check=True)
    if sha256(WEBVIEW.read_bytes()).hexdigest() != WEBVIEW_HASH:
        raise ValueError("Check the Microsoft WebView2 bootstrapper signature before updating its pinned hash.")
    return str(compiler), env


def artwork(folder):
    # Render the Cadence mark directly at the wizard's aspect ratio.
    bars = '<path d="M-42 -7v19 M-21 -27v53 M0 -45v90 M21 -27v53 M42 -11v20" ' \
           'stroke="#a1e7ca" stroke-width="11.5" stroke-linecap="round"/>' \
           '<circle cx="46" cy="-40" r="8.5" fill="#ffb779"/>'
    staff = "".join(f'<path d="M-10 {y} C65 {y+5} 105 {y-86} 185 {y-52}"/>' for y in range(279, 330, 11))
    sidebar = f'''<svg xmlns="http://www.w3.org/2000/svg" width="328" height="628" viewBox="0 0 164 314">
        <defs><linearGradient id="bg" x1="0" y1="0" x2=".7" y2="1">
        <stop stop-color="#305958"/><stop offset="1" stop-color="#0a2427"/></linearGradient></defs>
        <path fill="url(#bg)" d="M0 0h164v314H0z"/>
        <g transform="translate(82 127)">{bars}</g>
        <g stroke="#75c5ac" fill="none" opacity=".32">{staff}</g>
        </svg>'''
    with Image.open(io.BytesIO(resvg_py.svg_to_bytes(svg_string=sidebar))) as image:
        image.convert("RGB").save(folder / "cadence.bmp")


def inventory(payload, folder):
    files, dirs, seen = [], [], set()
    for entry in sorted(payload.rglob("*")):
        relative = entry.relative_to(payload)
        if entry.is_symlink() or (not entry.is_dir() and not entry.is_file()):
            raise ValueError(f"Unsupported installer entry {relative}")
        if relative.name in (".DS_Store", "Thumbs.db") or "__pycache__" in relative.parts:
            continue
        key = str(relative).casefold()
        if (key in seen or key in {"uninstall.exe", ".cadence-install"}
                or any(c in str(relative) for c in '$"<>:*?|\\\r\n')
                or entry.name.endswith((".", " ")) or PureWindowsPath(entry.name).is_reserved()):
            raise ValueError(f"Conflicting or invalid Windows path {relative}")
        seen.add(key)
        (dirs if entry.is_dir() else files).append(relative)
    for item in REQUIRED:
        if Path(item) not in files:
            raise ValueError(f"Missing payload file {item}")

    sizes = [(payload / item).stat().st_size for item in files]
    size = sum(sizes)
    if size + WEBVIEW.stat().st_size >= 1900 * 1024**2:
        raise ValueError("Payload too large for the standard NSIS stub")
    # Reserve enough space for full paths even for ordinary Win32 APIs.
    def units(item):
        return len(str(item).encode("utf-16-le")) // 2
    maximum = min(258 - max(map(units, files)), 246 - max(map(units, dirs)))
    if maximum < 80:
        raise ValueError(f"Windows payload leaves only {maximum} characters for the install folder")
    kib = sum((size + 4095) // 4096 * 4 for size in sizes) + 2048
    print(f"Packaging {len(files):,} files, {size / 1024**2:.1f} MiB. "
          f"Install folder limit {maximum} UTF-16 units.", flush=True)

    def target(item):
        return "$INSTDIR" + ("\\" + str(PureWindowsPath(item)) if item.parts else "")
    install, remove = [], []
    current = None
    for item in sorted(files, key=lambda p: (p.parent, p.name)):
        if item.parent != current:
            current = item.parent
            install.append(f'SetOutPath "{target(current)}"')
        install.append(f'File "{(payload / item).relative_to(ROOT).as_posix()}"')
        if item != Path("Cadence.exe"):
            remove.append(f'Delete "{target(item)}"')
    # The uninstaller embeds immutable exact names. User files and unknown
    # directories never enter this list, even if stored in the app folder.
    checks = [f'!insertmacro CheckFolder "{target(p)}"' for p in [Path(), *dirs]]
    cleanup = [f'RMDir "{target(item)}"' for item in reversed(dirs)]
    manifest = {"install": install, "remove": remove, "check": checks, "prune": cleanup}
    digest = sha256()
    for name, lines in manifest.items():
        content = ("\n".join(lines) + "\n").encode("utf-8-sig")
        (folder / f"{name}.nsh").write_bytes(content)
        digest.update(content)
    return dict(INVENTORY=digest.hexdigest(), MAXROOT=maximum, KIB=kib, MIB=(kib + 1023) // 1024)


def build(smoke=False):
    compiler, env = prerequisites()
    work = ROOT / (".cache/nsis-check" if smoke else ".cache")
    work.mkdir(parents=True, exist_ok=True)
    output = work / "dummy-setup.exe" if smoke else ROOT / "output/windows/Cadence-Setup-x64.exe"
    with TemporaryDirectory(dir=work, prefix="nsis-") as temp:
        folder = Path(temp)
        payload = ROOT / "build/windows-payload"
        if smoke:
            payload = folder / "small"
            for name in (*REQUIRED, "runtime/Lib/Includes a space/metadata.txt"):
                fixture = payload / name
                fixture.parent.mkdir(parents=True, exist_ok=True)
                fixture.write_text("Installer compilation fixture", encoding="ascii")
        values = inventory(payload, folder)
        artwork(folder)
        defs = [f"-D{key}={value}" for key, value in values.items()]
        subprocess.run([compiler, "-NOCD", "-V3", "-WX",
                        "-DWORK=" + folder.relative_to(ROOT).as_posix(), *defs, "Windows/setup.nsi"],
                       cwd=ROOT, env=env, check=True)
        installer = folder / "Cadence-Setup-x64.exe"
        with installer.open("rb") as stream:
            if stream.read(2) != b"MZ" or installer.stat().st_size >= 2**31:
                raise ValueError("Unexpected NSIS executable")
        output.parent.mkdir(parents=True, exist_ok=True)
        os.replace(installer, output)
        print(f"Created {output.relative_to(ROOT)} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke-test", action="store_true")
    build(parser.parse_args().smoke_test)
