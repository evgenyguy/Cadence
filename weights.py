"""Install and verify the two local model files. Only setup needs a network."""
from hashlib import file_digest
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

MODELS = Path(__file__).resolve().parent / "models"
DEM = "5c90dfd2-34c22ccb.th"
PITCH = "nmp.onnx"
HASHES = {
    DEM: "34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd",
    PITCH: "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec"
}

def valid(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest() == digest

def checked(name):
    path = MODELS / name
    if not valid(path, HASHES[name]):
        raise ValueError("Model verification failed. Run the setup script again.")
    return str(path)

if __name__ == "__main__":
    MODELS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=MODELS) as tmp:
        if not valid(MODELS / DEM, HASHES[DEM]):
            path = Path(tmp, DEM)
            subprocess.run(["curl","-fL","--retry","2","-o",str(path),
                            "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/" + DEM], check=True)
            if not valid(path, HASHES[DEM]):
                raise ValueError("Unexpected Demucs file")
            path.replace(MODELS / DEM)
        if not valid(MODELS / PITCH, HASHES[PITCH]):
            subprocess.run([sys.executable, "-m", "pip", "download", "--only-binary=:all:",
                            "--no-deps", "-d", tmp, "basic-pitch==0.4.0"], check=True)
            wheel = next(Path(tmp).glob("*.whl"))
            if not valid(wheel, "738adb503aae7fdfc7d1e1511aa0ce35052315f260a19531ef4c356708425db0"):
                raise ValueError("Unexpected Basic Pitch package")
            with zipfile.ZipFile(wheel) as z:
                (MODELS / PITCH).write_bytes(z.read("basic_pitch/saved_models/icassp_2022/nmp.onnx"))
    for name in HASHES:
        print("Verified", checked(name))
