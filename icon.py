from pathlib import Path
import resvg_py

source = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
<defs><linearGradient id="bg" x1="0" x2=".66" y1="0" y2="1"><stop stop-color="#305958"/><stop offset="1" stop-color="#0a2427"/></linearGradient>
<linearGradient id="bars" x1="0" x2=".4" y1="0" y2="1"><stop stop-color="#c9ffe5"/><stop offset="1" stop-color="#72cbae"/></linearGradient></defs>
<rect x="98" y="114" width="828" height="828" rx="190" fill="#000" opacity=".12"/>
<rect x="98" y="98" width="828" height="828" rx="190" fill="url(#bg)" stroke="#325655" stroke-width="4"/>
<path d="M245 472v129 M367 354v334 M489 246v532 M611 352v344 M733 445v154" stroke="url(#bars)" stroke-width="68" stroke-linecap="round"/>
<circle cx="755" cy="278" r="53" fill="#ffb77a"/>
</svg>"""
target = Path(".cache/Cadence.iconset")
target.mkdir(parents=True,exist_ok=True)
for n in (16,32,128,256,512):
    for scale in (1,2):
        name = f"icon_{n}x{n}" + ("@2x" if scale==2 else "") + ".png"
        (target/name).write_bytes(resvg_py.svg_to_bytes(svg_string=source,width=n*scale))
from PIL import Image
Image.open(target/"icon_512x512@2x.png").save(".cache/Cadence.icns")
