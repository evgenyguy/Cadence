"""Output from one score revision, including single-part exports."""
import io

def pdf_file(title, pages):
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from PIL import Image
    import resvg_py
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4, pageCompression=1)
    pdf.setTitle(title)
    pdf.setAuthor("Cadence")
    for svg in pages:
        png = resvg_py.svg_to_bytes(svg_string=svg, width=2480, background="#ffffff")
        with Image.open(io.BytesIO(png)) as image:
            pdf.drawImage(ImageReader(image.convert("L")), 0, 0, width=A4[0], height=A4[1])
        pdf.showPage()
    pdf.save()
    return output.getvalue()

def midi_file(data, part="all"):
    import mido
    midi = mido.MidiFile(ticks_per_beat=480, charset="utf8")
    tempo = mido.bpm2tempo(data["bpm"])
    meta = midi.add_track(data["title"])
    meta.append(mido.MetaMessage("set_tempo", tempo=tempo))
    meta.append(mido.MetaMessage("time_signature", numerator=data["meter"], denominator=4))
    programs = {"vocals":53, "bass":33, "guitar":25}
    def tick(time):
        return max(0,round(mido.second2tick(time-data["offset"],480,tempo)))
    for i, line in enumerate(data["parts"]):
        if part not in ("all",line["id"]):
            continue
        channel = 9 if line["id"]=="drums" else i
        track = midi.add_track(line["name"])
        track.append(mido.Message("program_change", program=programs.get(line["id"],0), channel=channel))
        messages = []
        for event in line["notes"]:
            if event["end"] <= data["offset"]:
                continue
            start = tick(event["start"])
            note = event["pitch"]
            messages.append((start,1,note,event["velocity"]))
            messages.append((max(start+1,tick(event["end"])),0,note,0))
        prev = 0
        for pos, on, pitch, velocity in sorted(messages):
            track.append(mido.Message("note_on" if on else "note_off", note=pitch,
                                      velocity=velocity, time=pos-prev, channel=channel))
            prev = pos
    out = io.BytesIO()
    midi.save(file=out)
    return out.getvalue()
