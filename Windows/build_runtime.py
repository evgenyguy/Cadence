"""Cross-build the private CPython 3.12 x64 runtime for Cadence.

Run with the project's Python and pip. The build host does not import any
Windows package. The wheel lock targets Windows, including Windows-only
requirements which pip on macOS does not discover via --platform.
"""

from collections import defaultdict
from email.parser import BytesParser
from hashlib import file_digest
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
from zipfile import ZipFile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name, parse_wheel_filename


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
CACHE = PROJECT / ".cache" / "winpython"
WHEELS = CACHE / "wheels"
OUTPUT = PROJECT / "build" / "windows-payload" / "runtime"
LOCK = HERE / "runtime.lock"
PYTHON_ARCHIVE = CACHE / "cpython-3.12.16-windows.tar.gz"
PYTHON_URL = ("https://releases.astral.sh/github/python-build-standalone/releases/download/"
              "20261211/cpython-3.12.16%2B20261211-x86_64-pc-windows-msvc-install_only_stripped.tar.gz")
PYTHON_HASH = "7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd"
PEFILE = CACHE / "pefile-2024.8.26-py3-none-any.whl"
PEFILE_HASH = "76f8b485dcd3b1bb8166f1128d395fa3d87af26360c2358fb75b80019b957c6f"
SITE = Path("Lib", "site-packages")
PTH = ".\nDLLs\nLib\nLib\\site-packages\n..\\engine\nimport site\n"
WINDOWS = dict(os_name="nt", sys_platform="win32", platform_system="Windows",
               platform_release="10", platform_machine="AMD64", python_version="3.12",
               python_full_version="3.12.16", platform_python_implementation="CPython",
               implementation_name="cpython", implementation_version="3.12.16", extra="")


def digest(path):
    with path.open("rb") as binary:
        return file_digest(binary, "sha256").hexdigest()


def fetch():
    WHEELS.mkdir(parents=True, exist_ok=True)
    if not PYTHON_ARCHIVE.exists() or digest(PYTHON_ARCHIVE) != PYTHON_HASH:
        subprocess.run(["curl", "--retry", "3", "-fLsS", "-o", str(PYTHON_ARCHIVE), PYTHON_URL],
                       check=True)
        if digest(PYTHON_ARCHIVE) != PYTHON_HASH:
            raise ValueError("CPython download failed integrity check")
    pip = [sys.executable, "-B", "-s", "-m", "pip", "download", "--disable-pip-version-check",
           "--no-cache-dir", "--no-deps", "--only-binary=:all:"]
    if not PEFILE.exists():
        subprocess.run([*pip, "--dest", str(CACHE), "pefile==2024.8.26"], check=True)
    if digest(PEFILE) != PEFILE_HASH:
        raise ValueError("Unexpected hash for the PE inspection tool")
    expected = {line.split("--hash=sha256:")[1] for line in LOCK.read_text().splitlines()
                if line and not line.startswith("#")}
    available = {digest(w): w for w in WHEELS.glob("*.whl")}
    if expected - available.keys():
        subprocess.run([*pip, "--dest", str(WHEELS), "--require-hashes", "--implementation", "cp",
                        "--platform", "win_amd64", "--python-version", "3.12", "--abi", "cp312",
                        "-r", str(LOCK)], check=True)
        available = {digest(w): w for w in WHEELS.glob("*.whl")}
    if expected - available.keys():
        raise ValueError("Missing or incorrectly hashed Windows wheel")
    return sorted(available[h] for h in expected)


def verify_metadata(wheels):
    versions = {}
    requirements = [("Cadence", req) for req in (PROJECT / "requirements.txt").read_text().splitlines()
                    if req and not req.startswith("#")]
    for wheel in wheels:
        name, version, _, tags = parse_wheel_filename(wheel.name)
        if name in versions or not all(t.platform in {"win_amd64", "any"} for t in tags):
            raise ValueError(f"Duplicate or non-Windows wheel {wheel.name}")
        with ZipFile(wheel) as z:
            entry = next(n for n in z.namelist() if n.endswith(".dist-info/METADATA"))
            metadata = BytesParser().parsebytes(z.read(entry))
            if canonicalize_name(metadata["Name"]) != name or str(version) != metadata["Version"]:
                raise ValueError(f"Mismatched wheel metadata in {wheel.name}")
            versions[name] = str(version)
            requirements.extend((name, req) for req in metadata.get_all("Requires-Dist", []))
    for package, spec in requirements:
        req = Requirement(spec)
        if req.marker and not req.marker.evaluate(WINDOWS):
            continue
        installed = versions.get(canonicalize_name(req.name))
        if not installed or installed not in req.specifier:
            raise ValueError(f"{package} requires {req}, found {installed}")
    return versions


def unpack_python(root):
    # Keep actual stdlib source files for libraries that inspect Python code.
    with tarfile.open(PYTHON_ARCHIVE, "r:gz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            path = PurePosixPath(member.name).relative_to("python")
            if ".." in path.parts or path.is_absolute():
                raise ValueError(member.name)
            if path.parts[0] not in {"Lib", "DLLs", "python.exe", "python3.dll", "python312.dll",
                                     "LICENSE.txt"}:
                continue
            if {"site-packages", "__pycache__", "tkinter", "idlelib", "turtledemo", "ensurepip",
                "test"} & set(path.parts):
                continue
            if path.name.startswith(("_test", "_ctypes_test", "_tkinter", "tcl86t", "tk86t")):
                continue
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as src, dest.open("wb") as out:
                shutil.copyfileobj(src, out)
    (root / "python312._pth").write_text(PTH, encoding="ascii")


def unpack_wheel(wheel, root):
    with ZipFile(wheel) as z:
        for member in z.infolist():
            if member.is_dir():
                continue
            path = PurePosixPath(member.filename)
            if ".." in path.parts or path.is_absolute() or "\\" in member.filename or ":" in member.filename:
                raise ValueError(member.filename)
            # Omit development libraries and launchers. The static oneDNN .lib
            # alone adds 2 GiB. Inference loads the already linked torch_cpu.dll.
            if path.suffix in {".lib", ".pdb", ".pyi", ".pyc"}:
                continue
            if member.filename.startswith(("torch/include/", "torch/bin/", "torch/share/cmake/")):
                continue
            if path.parts[0] == "setuptools" and path.suffix == ".exe":
                continue
            # These optional backends require external FFmpeg 4, 5 or 6 DLLs.
            # Cadence uses the separate static imageio-ffmpeg executable instead.
            if path.parts[:2] == ("torio", "lib") and path.suffix == ".pyd":
                continue
            dest = root / SITE / path
            if path.parts[0].endswith(".data"):
                if path.parts[1] != "data":
                    raise ValueError(f"Unhandled wheel layout {path}")
                if path.parts[0].startswith("msvc_runtime-"):
                    # The wheel provides both base and venv layouts. Scripts/
                    # includes the complete matching vcruntime and msvcp set.
                    if path.parts[2] != "Scripts" or path.suffix != ".dll":
                        continue
                    dest = root / path.name
                else:
                    dest = root.joinpath(*path.parts[2:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as src, dest.open("wb") as out:
                shutil.copyfileobj(src, out)


# System DLLs or API sets shipped by Windows 10/11. The MSVC runtime is
# deliberately excluded here. It must be in the app directory.
SYSTEM_DLLS = set("""
advapi32 avicap32 avrt bcrypt bcryptprimitives cabinet combase comctl32 comdlg32
crypt32 d3d11 d3dcompiler_47 dbghelp dxgi gdi32 imagehlp imm32 iphlpapi kernel32 msi
msimg32 msvcrt ncrypt netapi32 ntdll ole32 oleaut32 pdh powrprof propsys psapi
rpcrt4 setupapi shell32 shlwapi user32 userenv version winmm wintrust ws2_32
""".split())


def verify_files(root):
    sys.path.insert(0, str(PEFILE))
    import pefile
    required = ["python.exe", "python312.dll", "python3.dll", "vcruntime140.dll",
                "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll", "vcomp140.dll",
                "Lib/encodings/__init__.py", "DLLs/_ctypes.pyd"]
    required += [SITE / item for item in (
        "torch/lib/torch_cpu.dll", "torch/lib/libiomp5md.dll", "torch/lib/fbgemm.dll",
        "torchaudio/lib/_torchaudio.pyd", "demucs/htdemucs.py", "demucs/states.py",
        "onnxruntime/capi/onnxruntime_pybind11_state.pyd", "_soundfile_data/libsndfile_x64.dll",
        "imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v9.0.2.exe", "verovio/_verovio.pyd",
        "verovio/data/Bravura.xml", "verovio/data/Bravura.css", "verovio/data/Bravura/E0A4.xml",
        "resvg_py/resvg_py.pyd", "reportlab/fonts/Vera.ttf")]
    for item in required:
        if not (root / item).is_file():
            raise ValueError(f"Missing runtime resource {item}")
    if (root / "python312._pth").read_text() != PTH:
        raise ValueError("Unexpected module search path")
    binaries = []
    for path in root.rglob("*"):
        if path.is_symlink() or path.suffix in {".dylib", ".so", ".pyc"}:
            raise ValueError(f"Foreign file in bundle {path}")
        if path.suffix.lower() in {".exe", ".dll", ".pyd"}:
            binaries.append(path)
        if path.is_file() and path.suffix in {".py", ".pth", "._pth", ".json", ".txt", ".cfg"}:
            if str(PROJECT).encode() in path.read_bytes():
                raise ValueError(f"Build path in {path}")
    available = {path.name.lower() for path in binaries}
    # Large C++ libraries such as Torch exceed pefile's default limits for
    # exported function counts and mangled C++ function name lengths.
    pefile.MAX_IMPORT_NAME_LENGTH = pefile.MAX_SYMBOL_NAME_LENGTH = 16384
    imports = defaultdict(set)
    exports = defaultdict(set)
    for path in binaries:
        pe = pefile.PE(str(path), fast_load=True, max_symbol_exports=524288)
        try:
            if pe.FILE_HEADER.Machine != 0x8664:
                raise ValueError(f"Expected AMD64 binary at {path}")
            pe.parse_data_directories(directories=[0, 1, 13])
            if hasattr(pe, "DIRECTORY_ENTRY_EXPORT"):
                for symbol in pe.DIRECTORY_ENTRY_EXPORT.symbols:
                    exports[path.name.lower()].update((symbol.name, symbol.ordinal))
            for table in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
                for entry in getattr(pe, table, []):
                    dll = entry.dll.decode().lower()
                    if dll in available:
                        imports[dll].update(s.name or s.ordinal for s in entry.imports)
                        continue
                    if dll.startswith(("api-ms-win-", "ext-ms-win-")):
                        continue
                    if dll.removesuffix(".dll") not in SYSTEM_DLLS:
                        raise ValueError(f"{path} requires missing DLL {dll}")
        finally:
            pe.close()
    for dll, symbols in imports.items():
        missing = symbols - exports[dll]
        if missing:
            raise ValueError(f"{dll} lacks imported symbol {next(iter(missing))}")
    count = sum(map(len, imports.values()))
    print(f"Verified {len(binaries)} x64 binaries, {count} imports from local DLLs and required resources.")


def main():
    wheels = fetch()
    packages = verify_metadata(wheels)
    manifest = ["CPython 3.12.16 Windows x64 build 20261211", f"CPython SHA256 {PYTHON_HASH}",
                f"Wheel lock SHA256 {digest(LOCK)}"]
    manifest.extend(f"{name}=={ver}" for name, ver in sorted(packages.items()))
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        runtime = Path(tmp) / "runtime"
        unpack_python(runtime)
        for wheel in wheels:
            unpack_wheel(wheel, runtime)
        (runtime / "cadence-runtime.txt").write_text("\n".join(manifest) + "\n", encoding="utf-8")
        verify_files(runtime)
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        previous = Path(tmp) / "old"
        if OUTPUT.is_symlink():
            raise ValueError(f"Refusing to replace symlink {OUTPUT}")
        if OUTPUT.exists():
            if not (OUTPUT / "cadence-runtime.txt").is_file():
                raise ValueError(f"Unrecognized runtime directory {OUTPUT}")
            OUTPUT.rename(previous)
        try:
            runtime.rename(OUTPUT)
        except BaseException:
            if previous.exists():
                previous.rename(OUTPUT)
            raise
    print(f"Built {OUTPUT} with {len(packages)} pinned wheels.")


if __name__ == "__main__":
    main()
