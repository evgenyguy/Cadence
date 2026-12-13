"""Turn a timed transcription into printable A4 pages and editable MusicXML."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from importlib.resources import files
import math
import re
from statistics import median
from threading import Lock
import xml.etree.ElementTree as ET

import verovio


# MusicXML divisions per quarter note. The smallest printable value is a 16th.
DIV = 4
_VALUES = {
    24: "whole", 16: "whole", 12: "half", 8: "half",
    6: "quarter", 4: "quarter", 3: "eighth", 2: "eighth", 1: "16th",
}
_NAMES = "C C# D Eb E F F# G Ab A Bb B".split()
_DRUMS = {36: ("Kick", "F", 4), 38: ("Snare", "C", 5), 42: ("Hi-hat", "G", 5)}
_ABBREV = {"bass": "Bs.", "vocals": "V.", "guitar": "Gtr.", "drums": "Dr.",
           "piano": "Pno.", "other": "Other"}
_KINDS = {"": "major", "m": "minor", "7": "dominant", "maj7": "major-seventh",
          "m7": "minor-seventh", "dim": "diminished", "aug": "augmented",
          "sus2": "suspended-second", "sus4": "suspended-fourth"}
_ENGRAVING = Lock()


@dataclass(frozen=True)
class _Key:
    fifths: int = 0
    mode: str = ""

    @classmethod
    def parse(cls, name):
        match = re.fullmatch(r"([A-G])([b#]?) (major|minor)", name or "")
        if not match:
            return cls()
        letter, sign, mode = match.groups()
        count = "FCGDAEB".index(letter) - 1 + {"b": -7, "": 0, "#": 7}[sign]
        if mode == "minor":
            count -= 3
        if abs(count) > 7:
            count += 12 if count < 0 else -12
        return cls(count, mode)

    def spell(self, written):
        """Return step, octave, alteration and the default alteration in this key."""
        octave, pc = divmod(written, 12)
        number = self.fifths
        if number < 0:
            name = "C Db D Eb E F Gb G Ab A Bb B".split()[pc]
            if number <= -6 and pc == 11:
                name, octave = "Cb", octave + 1
            if number == -7 and pc == 4:
                name = "Fb"
        elif number > 0:
            name = "C C# D D# E F F# G G# A A# B".split()[pc]
            if number >= 6 and pc == 5:
                name = "E#"
            if number == 7 and pc == 0:
                name, octave = "B#", octave - 1
        else:
            name = _NAMES[pc]
        step = name[0]
        default = int(step in "FCGDAEB"[:max(number, 0)]) - int(step in "BEADGCF"[:max(-number, 0)])
        return step, octave - 1, name.count("#") - name.count("b"), default


def _tag(parent, name, value=None, **attrs):
    child = ET.SubElement(parent, name, attrs)
    if value is not None:
        child.text = str(value)
    return child


def _label(value, limit):
    text = " ".join("".join(c for c in str(value) if c.isprintable()).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _timeline(notes, ticks, offset, rate, percussion):
    """Each tick maps sounding pitches to (attack, release) for ties and retriggers."""
    strikes = {}
    for event in notes:
        pitch = int(event["pitch"])
        if not 0 <= pitch <= 127 or (percussion and pitch not in _DRUMS):
            continue
        start = max(0, round((event["start"] - offset) * rate))
        end = round((event["end"] - offset) * rate)
        if start >= ticks or event["end"] <= offset or event["end"] <= event["start"]:
            continue
        strikes[start, pitch] = max(start + 1, end, strikes.get((start, pitch), 0))

    attacks = sorted({start for start, _ in strikes} | {ticks})
    timeline = [dict() for _ in range(ticks)]
    following = {}
    for (start, pitch), end in sorted(strikes.items(), reverse=True):
        if percussion:
            # A drum hit lasts to the next strike or the end of this beat.
            end = min(attacks[bisect_left(attacks, start + 1)], (start // DIV + 1) * DIV)
        else:
            # Close tiny release gaps at grid-aligned attacks to avoid spurious rests.
            idx = bisect_left(attacks, end)
            if idx < len(attacks) and attacks[idx] == end + 1 and end % 2 and end - start >= 2:
                end += 1
        end = min(end, following.get(pitch, ticks))
        following[pitch] = start
        for i in range(start, end):
            timeline[i][pitch] = (start, end)
    return timeline


def _segments(timeline, lo, hi):
    """Split a bar at changes of pitch set, then at readable duration boundaries."""
    pos = lo
    while pos < hi:
        stop = pos + 1
        while stop < hi and timeline[stop] == timeline[pos]:
            stop += 1
        while pos < stop:
            limit = stop - pos
            if pos % DIV:
                limit = min(limit, DIV - pos % DIV)
            rest = not timeline[pos]
            length = next(n for n in _VALUES if n <= limit and (not rest or n in (16, 8, 4, 2, 1)))
            yield pos, length, timeline[pos]
            pos += length


def _beams(segments, i):
    """Group short notes within each beat. Add hooks for mixed 8ths and 16ths."""
    pos, length, pitches = segments[i]
    if not pitches or length >= DIV:
        return
    for level, threshold in enumerate((3, 1), 1):
        if length > threshold:
            break

        def adjacent(j):
            if 0 <= j < len(segments):
                when, duration, sound = segments[j]
                return sound and when // DIV == pos // DIV and duration <= threshold
            return False

        left, right = adjacent(i - 1), adjacent(i + 1)
        if not (left or right):
            if level == 2:
                yield level, "backward hook" if pos % DIV >= 2 else "forward hook"
            break
        yield level, "continue" if left and right else "end" if left else "begin"


def _staff(bar, timeline, lo, hi, staff, drums, transpose, part_id, signature):
    segments = list(_segments(timeline, lo, hi))
    accidentals = {}
    if not any(notes for _, _, notes in segments):
        note = _tag(bar, "note")
        _tag(note, "rest", measure="yes")
        _tag(note, "duration", hi - lo)
        if staff:
            _tag(note, "voice", staff)
            _tag(note, "staff", staff)
        return
    for idx, (pos, length, sounding) in enumerate(segments):
        for k, midi in enumerate(sorted(sounding) or [None]):
            note = _tag(bar, "note")
            if k:
                _tag(note, "chord")
            ties = []
            accidental = None
            if midi is None:
                _tag(note, "rest")
            elif drums:
                _, step, octave = _DRUMS[midi]
                pitch = _tag(note, "unpitched")
                _tag(pitch, "display-step", step)
                _tag(pitch, "display-octave", octave)
            else:
                start, end = sounding[midi]
                if pos > start:
                    ties.append("stop")
                if pos + length < end:
                    ties.append("start")
                step, octave, alter, default = signature.spell(midi + transpose)
                pitch = _tag(note, "pitch")
                _tag(pitch, "step", step)
                if alter:
                    _tag(pitch, "alter", alter)
                _tag(pitch, "octave", octave)
                if pos == start and accidentals.get((step, octave), default) != alter:
                    accidental = {-1: "flat", 0: "natural", 1: "sharp"}[alter]
                    accidentals[step, octave] = alter
            _tag(note, "duration", length)
            for tie in ties:
                _tag(note, "tie", type=tie)
            if drums and midi is not None:
                _tag(note, "instrument", id=f"{part_id}-I{midi}")
            if staff:
                _tag(note, "voice", staff)
            _tag(note, "type", _VALUES[length])
            if length in (3, 6, 12, 24):
                _tag(note, "dot")
            if accidental:
                _tag(note, "accidental", accidental)
            if drums and midi is not None:
                _tag(note, "stem", "up")
                if midi == 42:
                    _tag(note, "notehead", "x")
            if staff:
                _tag(note, "staff", staff)
            if k == 0:
                for level, action in _beams(segments, idx):
                    _tag(note, "beam", action, number=str(level))
            if ties:
                notations = _tag(note, "notations")
                for tie in ties:
                    _tag(notations, "tied", type=tie)


def _harmonies(chords, ticks, offset, rate, size):
    changes = {}
    for event in chords:
        tick = max(0, round((event["time"] - offset) * rate))
        if tick < ticks:
            changes[tick] = event["name"].replace("♯", "#").replace("♭", "b")
    result = defaultdict(list)
    previous = "N"
    for tick, name in sorted(changes.items()):
        if name != previous:
            result[tick // size].append((tick % size, name))
            previous = name
    return result


def _harmony(bar, position, name):
    match = re.fullmatch(r"([A-G])([#b]?)(.*)", name)
    if match and match[3] in _KINDS:
        harmony = _tag(bar, "harmony", placement="above")
        root = _tag(harmony, "root")
        _tag(root, "root-step", match[1])
        if match[2]:
            _tag(root, "root-alter", 1 if match[2] == "#" else -1)
        _tag(harmony, "kind", _KINDS[match[3]], text=match[3])
    elif name == "N":
        harmony = _tag(bar, "direction", placement="above")
        _tag(_tag(harmony, "direction-type"), "words", "N.C.")
    else:
        return
    if position:
        _tag(harmony, "offset", position)


def _attributes(bar, meter, clefs, transpose, signature):
    attrs = _tag(bar, "attributes")
    _tag(attrs, "divisions", DIV)
    key = _tag(attrs, "key")
    _tag(key, "fifths", signature.fifths)
    if signature.mode:
        _tag(key, "mode", signature.mode)
    time = _tag(attrs, "time")
    _tag(time, "beats", meter)
    _tag(time, "beat-type", 4)
    if len(clefs) > 1:
        _tag(attrs, "staves", len(clefs))
    for i, sign in enumerate(clefs, 1):
        clef = _tag(attrs, "clef", number=str(i))
        _tag(clef, "sign", sign)
        if sign != "percussion":
            _tag(clef, "line", 2 if sign == "G" else 4)
    if transpose:
        shift = _tag(attrs, "transpose")
        _tag(shift, "chromatic", 0)
        _tag(shift, "octave-change", -1)


def _staves(key, pitches, timeline):
    if key == "drums":
        return ["percussion"], [timeline]
    # A mixed accompaniment sometimes includes another, higher melody. Separate
    # registers onto two staves only when they regularly sound at the same time.
    split = None
    if key == "piano" and min(pitches) <= 52 and max(pitches) >= 64:
        split = 60
    elif key == "other" and max(pitches) - min(pitches) >= 19:
        cutoff = 69 if median(pitches) >= 60 else 60
        active = [frame for frame in timeline if frame]
        overlap = sum(min(frame) < cutoff <= max(frame) for frame in active)
        if overlap > 0.2 * len(active):
            split = cutoff
    if split:
        lines = [[{p: s for p, s in frame.items() if (p < split) == low}
                  for frame in timeline] for low in (False, True)]
        return ["G", "F" if split == 60 else "G"], lines
    low = key == "bass" or (key != "guitar" and median(pitches) < 57)
    return ["F" if low else "G"], [timeline]


def _musicxml(data, part):
    bpm = float(data["bpm"])
    meter = int(data.get("meter", 4))
    offset = float(data.get("offset", 0))
    if bpm <= 0 or not 1 <= meter <= 12:
        raise ValueError("Check the tempo and meter.")
    parts = [p for p in data["parts"] if part == "all" or part == p["id"]]
    if not parts:
        if part != "all":
            raise ValueError("This part is unavailable.")
        parts = [{"id": "music", "name": "Music", "notes": []}]
    rate = DIV * bpm / 60
    size = meter * DIV
    length = round((data["duration"] - offset) * rate)
    bars = max(1, math.ceil(length / size))
    # Avoid an extra empty bar just for the release tail. Use the same bar count
    # for individual parts and the conductor score, including rests between hits.
    if bars > 1 and length % size:
        cutoff = (bars - 1) * size
        last = max((n["end"] for p in data["parts"] for n in p["notes"]), default=None)
        if last is not None and round((last - offset) * rate) <= cutoff:
            bars -= 1
    ticks = bars * size
    changes = _harmonies(data.get("chords", []), ticks, offset, rate, size)
    root = ET.Element("score-partwise", version="4.0")
    _tag(_tag(root, "work"), "work-title", _label(data.get("title") or "Untitled", 48))
    roster = _tag(root, "part-list")
    staff_count = 0
    for index, source in enumerate(parts, 1):
        key = source["id"]
        part_id = f"P{index}"
        name = _label(source["name"], 18)
        entry = _tag(roster, "score-part", id=part_id)
        _tag(entry, "part-name", name)
        _tag(entry, "part-abbreviation", _ABBREV.get(key, name[:4] + "."))
        notes = source["notes"]
        pitches = [n["pitch"] for n in notes] or [60]
        drums = key == "drums"
        signature = _Key() if drums else _Key.parse(data.get("key"))
        # Guitar and electric bass are conventionally written an octave up.
        transpose = 12 if key in ("bass", "guitar") else 0
        if drums:
            for pitch, (instrument, _, _) in _DRUMS.items():
                details = _tag(entry, "score-instrument", id=f"{part_id}-I{pitch}")
                _tag(details, "instrument-name", instrument)
            for pitch in _DRUMS:
                midi = _tag(entry, "midi-instrument", id=f"{part_id}-I{pitch}")
                _tag(midi, "midi-channel", 10)
                _tag(midi, "midi-unpitched", pitch + 1)
        clefs, lines = _staves(key, pitches, _timeline(notes, ticks, offset, rate, drums))
        staff_count += len(clefs)
        output = _tag(root, "part", id=part_id)
        for i in range(bars):
            bar = _tag(output, "measure", number=str(i + 1))
            if i == 0:
                _attributes(bar, meter, clefs, transpose, signature)
                if index == 1:
                    direction = _tag(bar, "direction", placement="above")
                    mark = _tag(_tag(direction, "direction-type"), "metronome")
                    _tag(mark, "beat-unit", "quarter")
                    _tag(mark, "per-minute", round(bpm))
                    _tag(direction, "sound", tempo=str(round(bpm, 3)))
            if index == 1:
                for tick, chord in changes[i]:
                    _harmony(bar, tick, chord)
            for j, line in enumerate(lines):
                if j:
                    _tag(_tag(bar, "backup"), "duration", size)
                staff = j + 1 if len(lines) > 1 else None
                _staff(bar, line, i * size, (i + 1) * size, staff, drums, transpose, part_id, signature)
            if i == bars - 1:
                _tag(_tag(bar, "barline", location="right"), "bar-style", "light-heavy")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True).decode(), staff_count


def _portable_svg(page):
    # The offline print renderer cannot use Verovio's embedded WOFF2 text font.
    # Map text-only accidentals and the tempo mark to equivalent Unicode glyphs.
    symbols = {"\ueca5": "♩", "\uea64": "♭", "\uea65": "♮", "\uea66": "♯"}

    def replace(match):
        size = round(int(match[1]) * 0.6)
        return f'<tspan font-size="{size}px">{symbols[match[2]]}</tspan>'

    page = re.sub(r'<tspan font-family="Bravura" font-size="(\d+)px">([\ueca5\uea64-\uea66])</tspan>',
                  replace, page)
    page = page.replace(">\u2013\xa0<", "><").replace(">\xa0\u2013<", "><")
    return page.replace("font-weight:bold", "font-weight:normal")


def render_score(data: dict, part: str = "all") -> tuple[str, list[str]]:
    """Render all staves or one part. Input time fields are seconds."""
    xml, count = _musicxml(data, part)
    with _ENGRAVING:
        # Verovio's default resource directory is thread-local. Requests use
        # worker threads that may differ from the one that imported the package.
        verovio.setDefaultResourcePath(str(files("verovio") / "data"))
        toolkit = verovio.toolkit()
        toolkit.setOptions({
            "pageWidth": 2100, "pageHeight": 2970, "pageMarginTop": 110,
            "pageMarginBottom": 110, "pageMarginLeft": 125, "pageMarginRight": 125,
            "font": "Bravura", "unit": 7.3 if count > 4 else 8 if count > 2 else 8.6,
            "header": "auto", "footer": "none", "mnumInterval": 0,
            "condense": "none", "spacingStaff": 12 if count > 4 else 15,
            "spacingSystem": 9, "spacingLinear": 0.29,
            "breaksNoWidow": True, "minLastJustification": 0.4,
            "svgViewBox": True, "svgFormatRaw": True, "smuflTextFont": "none",
        })
        if not toolkit.loadData(xml) or not toolkit.getPageCount():
            raise ValueError("Could not engrave the score.")
        return xml, [_portable_svg(toolkit.renderToSVG(i))
                     for i in range(1, toolkit.getPageCount() + 1)]
