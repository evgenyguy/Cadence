"""Portable Cadence projects, without compression, code or user-supplied paths.

Version 1 contains a signature, version and JSON byte count, UTF-8 score,
length-prefixed PCM WAVs (mix, then each part in score order), and a SHA-256
digest of the preceding bytes. All integers are little endian. Audio streams
in blocks so a full-length recording does not need to fit in memory.
"""

from hashlib import sha256
import json
import os
import re
from struct import Struct
import wave


MAX_PROJECT = 1024 ** 3
MAX_SCORE = 12 * 1024 ** 2
MAX_NOTES = 120_000
MAX_CHORDS = 10_000
CHUNK = 1024 ** 2
MAGIC = b"CADENCE\0"
VERSION = 1
HEADER = Struct("<8sBI")
SIZE = Struct("<I")
DIGEST_SIZE = sha256().digest_size
PARTS = {"vocals", "piano", "guitar", "other", "bass", "drums"}
KEY = re.compile(r"Unknown|[A-G][#b]? (?:major|minor)")
CHORD = re.compile(r"N|[A-G][#b]?(?:m|7|maj7|m7|dim|aug|sus2|sus4)?")
RATE = 44_100


def _check(ok, message="The project contains invalid score data."):
    if not ok:
        raise ValueError(message)


def _number(value, low, high):
    # Reject booleans, nonfinite values and strings masquerading as numbers.
    return type(value) in (int, float) and low <= value <= high


def _validate(data):
    required = {"title", "duration", "bpm", "meter", "offset", "key", "waveform",
                "assumedTempo", "chords", "parts"}
    _check(isinstance(data, dict) and required <= data.keys() <= required | {"meterSet"})
    title = data["title"]
    _check(isinstance(title, str) and 0 < len(title) <= 80 and title.isprintable())
    duration = data["duration"]
    _check(_number(duration, 1, 900) and _number(data["bpm"], 30, 300))
    _check(type(data["meter"]) is int and 2 <= data["meter"] <= 7)
    _check(_number(data["offset"], 0, min(duration - .01, 10)))
    _check(isinstance(data["key"], str) and KEY.fullmatch(data["key"]))
    _check(type(data["assumedTempo"]) is bool and type(data.get("meterSet", False)) is bool)
    peaks = data["waveform"]
    _check(isinstance(peaks, list) and len(peaks) == 640 and all(_number(p, 0, 1) for p in peaks))

    chords = data["chords"]
    _check(isinstance(chords, list) and len(chords) <= MAX_CHORDS)
    previous = 0
    for event in chords:
        _check(isinstance(event, dict) and event.keys() == {"time", "name"})
        _check(_number(event["time"], previous, duration))
        _check(isinstance(event["name"], str) and CHORD.fullmatch(event["name"]))
        previous = event["time"]

    parts = data["parts"]
    _check(isinstance(parts, list) and 1 <= len(parts) <= len(PARTS))
    seen = set()
    count = 0
    for part in parts:
        fields = {"id", "name", "notes"}
        _check(isinstance(part, dict) and fields <= part.keys() <= fields | {"weak"})
        key = part["id"]
        _check(isinstance(key, str) and key in PARTS and key not in seen)
        seen.add(key)
        _check(part["name"] == key.title() and type(part.get("weak", False)) is bool)
        notes = part["notes"]
        _check(isinstance(notes, list))
        count += len(notes)
        _check(count <= MAX_NOTES, "The project contains too many notes.")
        previous = 0
        for event in notes:
            _check(isinstance(event, dict) and event.keys() == {"start", "end", "pitch", "velocity"})
            _check(_number(event["start"], previous, duration))
            _check(_number(event["end"], event["start"], duration + .001) and event["start"] < event["end"])
            pitch, velocity = event["pitch"], event["velocity"]
            _check(type(pitch) is int and (pitch in (36, 38, 42) if key == "drums" else 21 <= pitch <= 108))
            _check(type(velocity) is int and 1 <= velocity <= 127)
            previous = event["start"]


def _audio(data):
    frames = round(data["duration"] * RATE)
    yield "all.wav", 2, frames
    for part in data["parts"]:
        # Only allow-listed identifiers reach the filesystem.
        yield part["id"] + ".wav", 1, frames


def _check_size(length, channels, frames):
    padding = length - channels * frames * 2
    _check(44 <= padding <= 4096, "The project has an incorrect audio length.")


def _check_wav(stream, length, channels, frames):
    _check_size(length, channels, frames)
    try:
        with wave.open(stream, "rb") as audio:
            valid = (audio.getnchannels() == channels and audio.getnframes() == frames
                     and audio.getsampwidth() == 2 and audio.getframerate() == RATE
                     and audio.getcomptype() == "NONE" and stream.tell() + frames * channels * 2 == length)
    except (wave.Error, EOFError, OSError, RuntimeError) as e:
        raise ValueError("A project audio track is damaged.") from e
    _check(valid, "The project's tracks do not match its score.")
    stream.seek(0)


def _chunks(header, tracks):
    digest = sha256(header)
    yield header
    for stream, length in tracks:
        prefix = SIZE.pack(length)
        digest.update(prefix)
        yield prefix
        while length:
            block = stream.read(min(length, CHUNK))
            if not block:
                raise OSError("The audio file changed while saving.")
            digest.update(block)
            length -= len(block)
            yield block
    yield digest.digest()


def project_stream(data, folder, stack):
    """Open all audio handles before releasing the session lock."""
    _validate(data)
    score = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8")
    _check(len(score) <= MAX_SCORE, "The project score is too large to save.")
    header = HEADER.pack(MAGIC, VERSION, len(score)) + score
    total = len(header) + DIGEST_SIZE
    tracks = []
    for name, channels, frames in _audio(data):
        stream = stack.enter_context((folder / name).open("rb"))
        length = os.fstat(stream.fileno()).st_size
        _check_wav(stream, length, channels, frames)
        total += SIZE.size + length
        tracks.append((stream, length))
    _check(total <= MAX_PROJECT, "The project is too large to save.")
    return total, _chunks(header, tracks)


def _unique_fields(pairs):
    result = dict(pairs)
    _check(len(result) == len(pairs))
    return result


def read_project(stream, length, folder):
    """Read one bounded project into a new, empty staging directory."""
    _check(HEADER.size + DIGEST_SIZE < length <= MAX_PROJECT, "Choose a valid Cadence project.")
    remaining = length
    digest = sha256()

    def take(size):
        nonlocal remaining
        message = "The project is incomplete or damaged."
        _check(0 <= size <= remaining - DIGEST_SIZE, message)
        block = stream.read(size)
        remaining -= len(block)
        _check(len(block) == size, message)
        digest.update(block)
        return block

    try:
        data = _read_tracks(take, folder)
        _check(remaining == DIGEST_SIZE, "The project contains extra data.")
        checksum = stream.read(DIGEST_SIZE)
        remaining -= len(checksum)
        _check(checksum == digest.digest(),
               "The project is incomplete or damaged. Try another saved copy.")
        return data
    except ValueError:
        # Consume the bounded request body so a browser receives the helpful
        # validation message instead of a connection reset during its upload.
        while remaining:
            block = stream.read(min(CHUNK, remaining))
            if not block:
                break
            remaining -= len(block)
        raise


def _read_tracks(take, folder):
    magic, version, size = HEADER.unpack(take(HEADER.size))
    _check(magic == MAGIC, "Choose a .cadence project saved by Cadence.")
    _check(version == VERSION, "This project version is unsupported.")
    _check(0 < size <= MAX_SCORE, "The project has an invalid score length.")
    raw = take(size)
    # Limit containers before decoding, including deeply nested invalid input.
    _check(raw.count(b"[") < 1024 and raw.count(b"{") < MAX_NOTES + MAX_CHORDS + 1024)
    try:
        data = json.loads(raw.decode("utf8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError) as exc:
        raise ValueError("The project score is damaged.") from exc
    _validate(data)
    for name, channels, frames in _audio(data):
        size, = SIZE.unpack(take(SIZE.size))
        _check_size(size, channels, frames)
        with (folder / name).open("x+b") as track:
            left = size
            while left:
                block = take(min(CHUNK, left))
                track.write(block)
                left -= len(block)
            track.seek(0)
            _check_wav(track, size, channels, frames)
    return data
