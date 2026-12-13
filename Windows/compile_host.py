"""Cross-compile the x64 WinForms desktop window with Microsoft's Roslyn compiler."""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "Windows"
CACHE = ROOT / ".cache/winhost"
OUT = ROOT / "build/windows-payload"
TOOLS = CACHE / "dotnet"

def fetch(name,url,sha):
    file = CACHE/name
    if not file.exists():
        subprocess.run(["curl","-fsSL","--retry","3",url,"-o",str(file)],check=True)
    with file.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest() != sha:
            raise ValueError("Download checksum did not match for " + file.name)
    return file

def package(name,version,filename,folder,checksum,probe):
    file = fetch(filename,f"https://api.nuget.org/v3-flatcontainer/{name}/{version}/{name}.{version}.nupkg",checksum)
    if not (CACHE/folder/probe).exists():
        with zipfile.ZipFile(file) as z:
            z.extractall(CACHE/folder)

def compile_host():
    CACHE.mkdir(parents=True,exist_ok=True)
    OUT.mkdir(parents=True,exist_ok=True)
    n = "naudio"
    package("microsoft.netframework.referenceassemblies.net48","1.0.3","net48.zip","ref",
            "8a7e348538e7eb91351696911689f49e3d4f63f8bab517432bbe159b8b1104a2","build/.NETFramework/v4.8/mscorlib.dll")
    package("naudio.core","2.2.1","core.zip",n,"794645dbfd30e4880663d52d9d9224d55c301fa54228ff623c95d572c7887347","lib/netstandard2.0/NAudio.Core.dll")
    package("naudio.wasapi","2.2.1","wasapi.zip",n,"c8396b8dbab86a2619edfd9158beaf18c21cb86677099b5594950fd8651b9d1a","lib/netstandard2.0/NAudio.Wasapi.dll")
    package("microsoft.web.webview2","1.0.4370.26","webview.zip","webview",
            "1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4","lib/net462/Microsoft.Web.WebView2.Core.dll")
    license_file=fetch("NAudio-license.txt","https://raw.githubusercontent.com/naudio/NAudio/v2.2.1/license.txt",
                       "303e01786b271eb464b3f43d18a375f2f17d37bc708a37c2fdf45b289fb5bfaa")
    # The app targets the Windows .NET Framework, only the build machine needs a .NET SDK.
    sdk = TOOLS/"dotnet"
    if not sdk.exists():
        sdk = shutil.which("dotnet")
        if not sdk:
            raise RuntimeError("Install the .NET 8 SDK or put it under .cache/winhost/dotnet")
        sdk = Path(sdk).resolve()
    compiler = sorted((sdk.parent/"sdk").glob("*/Roslyn/bincore/csc.dll"))[-1]
    ref = CACHE/"ref/build/.NETFramework/v4.8"
    refs = [ref/(name+".dll") for name in (
        "mscorlib","System","System.Core","System.Windows.Forms","System.Drawing",
        "System.Net.Http","System.Web.Extensions","System.Xml","Facades/netstandard")]
    webview = CACHE/"webview"
    dependencies = [webview/"lib/net462"/("Microsoft.Web.WebView2."+dll+".dll") for dll in ("Core","WinForms")]
    dependencies += [CACHE/"naudio/lib/netstandard2.0"/("NAudio."+dll+".dll") for dll in ("Core","Wasapi")]
    command = [str(sdk),str(compiler),"-nologo","-nostdlib+","-langversion:10","-target:winexe",
        "-platform:x64","-optimize+","-deterministic+","-utf8output","-warnaserror+",
        "-out:"+str(OUT/"Cadence.exe"),"-win32icon:"+str(HERE/"Cadence.ico"),
        "-win32manifest:"+str(HERE/"app.manifest")]
    command += ["-reference:"+str(f) for f in refs+dependencies]
    command += [str(HERE/f) for f in ["Studio.cs","Recorder.cs"]]
    subprocess.run(command,check=True,env=dict(os.environ,DOTNET_CLI_HOME=str(CACHE),
             DOTNET_CLI_TELEMETRY_OPTOUT="1",DOTNET_NOLOGO="1"))
    for file in [*dependencies,webview/"runtimes/win-x64/native/WebView2Loader.dll", HERE/"Cadence.exe.config"]:
        shutil.copyfile(file,OUT/file.name)
    credits = OUT/"Notices"
    credits.mkdir(exist_ok=True)
    shutil.copyfile(license_file,credits/license_file.name)
    for name in ("NOTICE.txt","LICENSE.txt"):
        shutil.copyfile(webview/name,credits/("WebView2-"+name))
    print("Compiled Windows x64 host",OUT/"Cadence.exe")

if __name__=="__main__":
    compile_host()
