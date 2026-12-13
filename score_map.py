"""Map printed bars to page-relative rectangles, without embedding raw SVG in the UI."""
import re
import xml.etree.ElementTree as ET

LINE = re.compile(r"M(-?[\d.]+)[ ,]+(-?[\d.]+) L(-?[\d.]+)[ ,]+(-?[\d.]+)")
SHIFT = re.compile(r"translate\(([\d.]+)[, ]+([\d.]+)\)")


def measures(pages):
    layout = []
    try:
        for page in pages:
            root = ET.fromstring(page)
            drawing = root.find(".//{*}svg[@viewBox]")
            width, height = map(float, drawing.attrib["viewBox"].split()[-2:])
            margin = drawing.find('.//{*}g[@class="page-margin"]')
            dx, dy = map(float, SHIFT.fullmatch(margin.attrib["transform"]).groups())
            boxes = []
            for bar in margin.iterfind('.//{*}g[@class="measure"]'):
                lines = []
                for path in bar.iterfind('./{*}g[@class="staff"]/{*}path'):
                    match = LINE.fullmatch(path.get("d",""))
                    if match:
                        x, y, right, bottom = map(float, match.groups())
                        if y == bottom and right > x:
                            lines.append((x,y,right))
                if not lines:
                    return []
                x = min(left for left,_,_ in lines)
                y = min(top for _,top,_ in lines)
                right = max(stop for _,_,stop in lines)
                bottom = max(low for _,low,_ in lines)
                values = [(dx+x)/width,(dy+y-460)/height,(right-x)/width,(bottom-y+840)/height]
                boxes.append([round(n,6) for n in values])
            layout.append(boxes)
    except (ET.ParseError, KeyError, ValueError, AttributeError, ZeroDivisionError):
        # The paper itself remains available if the engraving format changes.
        return []
    return layout
