"""Local signal processing. All timestamps are seconds from the start of the mix."""
from functools import lru_cache
from pathlib import Path
import math
import os
import subprocess
import numpy as np
import soundfile as sf
from scipy import signal, ndimage
from weights import checked, DEM, PITCH

RATE = 44100
SR = RATE // 2
LIMIT = 900
PARTS = {"vocals": "Vocals", "piano": "Piano", "guitar": "Guitar",
         "other": "Other", "bass": "Bass", "drums": "Drums"}

def decode(source, dest):
    import imageio_ffmpeg
    # Restrict the decoder to local audio containers and reject playlists.
    result = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error",
        "-protocol_whitelist", "file", "-format_whitelist",
        "wav,mp3,flac,mov,mp4,m4a,3gp,3g2,mj2,aiff,ogg,aac,caf,matroska,webm,asf,wv,ape",
        "-i", str(source), "-map", "0:a:0", "-vn", "-t", str(LIMIT+1),
        "-ac", "2", "-ar", str(RATE), "-acodec", "pcm_s16le", "-y", str(dest)],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError("Could not open this audio. Try an unprotected WAV, MP3, FLAC, AIFF or M4A file.")
    duration = sf.info(dest).duration
    if duration < 1:
        raise ValueError("Use at least one second of music.")
    if duration > LIMIT:
        raise ValueError("Choose a recording up to 15 minutes long.")
    return duration

@lru_cache(maxsize=1)
def separator():
    import torch
    from demucs.states import load_model
    torch.set_num_threads(min(4, os.cpu_count() or 2))
    return load_model(checked(DEM)).eval()

def separate(mix, progress):
    """Overlap and crossfade on the CPU, keeping only mono stems in memory."""
    import torch
    model = separator()
    assert model.samplerate == RATE
    length = int(model.segment * RATE)
    overlap = length // 4
    stride = length - overlap
    n = len(mix)
    step_count = 1 + math.ceil(max(0, n - length) / stride)
    mono = mix.mean(axis=1)
    mean = mono.mean()
    scale = max(mono.std(), mix.std() * .1, 1e-6)
    del mono
    stems = np.zeros((len(model.sources), n), dtype=np.float32)
    weight = np.linspace(0, 1, overlap, dtype=np.float32)
    with torch.inference_mode():
        for i in range(step_count):
            progress(10 + 55*i/step_count, f"Separating instruments • {i+1} of {step_count}")
            start = i * stride
            sample = (mix[start:start+length] - mean) / scale
            left = (length - len(sample)) // 2
            padded = np.pad(sample, ((left, length - len(sample) - left), (0,0)))
            inp = torch.from_numpy(padded.T.copy()).unsqueeze(0)
            chunk = model(inp)[0].mean(dim=1).numpy()[:, left:left+len(sample)] * scale
            if i:
                chunk[:, :overlap] *= weight
                stems[:, start:start+overlap] *= (1 - weight)
            stems[:, start:start+len(sample)] += chunk
    return dict(zip(model.sources, stems))

@lru_cache(maxsize=1)
def pitch_model():
    import onnxruntime as ort
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    return ort.InferenceSession(checked(PITCH), sess_options=options, providers=["CPUExecutionProvider"])

def activations(audio, tick):
    # Keep 142 central frames per window. Space them by exactly 256 samples
    # to avoid errors accumulating when stitching a long song together.
    model = pitch_model()
    hop, frames, edge, size = 256, 142, 15, 43844
    count = math.ceil(len(audio) / hop)
    padded = np.pad(audio.astype(np.float32,copy=False), (hop*edge, size))
    notes = np.empty((count,88), dtype=np.float32)
    attacks = np.empty_like(notes)
    for pos in range(0, count, frames):
        tick(pos/count)
        window = padded[pos*hop:pos*hop+size]
        curves = model.run(["StatefulPartitionedCall:1","StatefulPartitionedCall:2"],
                           {"serving_default_input_2:0": window[None,:,None]})
        length = min(frames, count-pos)
        for target, curve in zip((notes, attacks), curves):
            target[pos:pos+length] = curve[0, edge:edge+length]
    return notes, attacks

def pitched_notes(audio, part="other", tick=lambda f:None):
    scores, onsets = activations(audio, tick)
    duration = len(audio) / SR
    dt = 256 / SR
    lo,hi = {"bass":(23,67),"vocals":(36,90),"guitar":(38,96)}.get(part,(21,108))
    peak = ndimage.maximum_filter1d(onsets, 7, axis=0)
    events = []
    for p in range(lo,hi+1):
        k = p-21
        strengths = scores[:,k]
        # Hysteresis with brief dropout tolerance and explicit rearticulations.
        active = ndimage.maximum_filter1d(strengths, size=5) >= .28
        bounds = np.flatnonzero(np.diff(np.r_[False,active,False].astype(np.int8)))
        triggers = np.flatnonzero((peak[:,k] == onsets[:,k]) & (onsets[:,k] > .52))
        for a,b in bounds.reshape(-1,2):
            a = int(a+2)
            b = int(b-2)
            cuts = [a] + [int(t) for t in triggers[(triggers>a+7) & (triggers<b-6)]] + [b]
            for start, end in zip(cuts,cuts[1:]):
                if end-start < 7:
                    continue
                attack = float(onsets[max(0,start-4):start+5,k].max())
                strength = float(strengths[start:end].mean())
                if strength < .34 or (attack < .37 and strength < .48):
                    continue
                events.append({"pitch":p, "start":round(start*dt,4),
                         "end":round(min(duration,end*dt),4),
                         "velocity":min(127, round(110*strength + 14*attack))})
    events.sort(key=lambda e: (e["start"], -e["velocity"]))
    if part != "bass":
        return events
    # A single bass line is a better first draft than printing the harmonics
    # of each pluck as octave chords. Favor the more stable note in a clash.
    line = []
    for event in events:
        if line:
            prev = line[-1]
            delta = event["start"] - prev["start"]
            if delta < .10 or (event["pitch"] == prev["pitch"] and delta < .17):
                if event["velocity"] > prev["velocity"]:
                    line[-1] = event
                continue
            if prev["end"] > event["start"] + .06 and prev["velocity"] > event["velocity"]+8:
                continue
            prev["end"] = min(prev["end"],event["start"])
        line.append(event)
    return line

def rms(track):
    if not len(track):
        return 0.0
    return float(np.sqrt(np.mean(np.square(track))))

def audible_events(events, stem, mix):
    # Basic Pitch normalizes each window separately. Tiny remnants left by
    # separation can look like confident notes while an instrument is silent.
    # Use the weaker of a stem-wide and local reference to keep quiet solos.
    level = rms(stem)
    heard = []
    for note in events:
        a = max(0,round(note["start"] * SR))
        b = min(len(stem),round(note["end"] * SR))
        floor = max(.002*level, min(.04*level, .03*rms(mix[a:b])))
        if rms(stem[a:b]) > floor:
            heard.append(note)
    return heard

def waveform(audio):
    bins = 640
    peak = np.max(np.abs(audio[:(len(audio)//bins)*bins].reshape(bins,-1)),axis=1)
    return np.round(peak / max(peak.max(),1e-5),3).tolist()

def analyze(source, folder, title, progress):
    import rhythm
    progress(1, "Reading audio")
    duration = decode(source, folder/"all.wav")
    mix, _ = sf.read(folder/"all.wav", dtype="float32")
    mono = signal.resample_poly(mix.mean(axis=1), 1, 2)
    level = rms(mono)
    if level < 0.0001:
        raise ValueError("This recording sounds silent. Check the input and try again.")
    progress(4, "Finding beats and chords")
    result = rhythm.analyze_mix(mono, SR)
    result.update(title=title, duration=duration, meter=4, parts=[], waveform=waveform(mono))
    result["assumedTempo"] = not result["bpm"]
    if result["assumedTempo"]:
        result["bpm"] = 100
    progress(7, "Loading the instrument model")
    stems = separate(mix, progress)
    del mix
    for i,(part, name) in enumerate(PARTS.items()):
        def tick(f):
            progress(65 + 32 * (i+f)/len(PARTS), "Transcribing " + name.lower())
        tick(0)
        track = signal.resample_poly(stems[part],1,2)
        relative = rms(track)/level
        # Separation always returns six channels, even when some are only bleed.
        if relative < .055:
            continue
        if part == "drums":
            notes = rhythm.drum_notes(track, SR, result["bpm"])
        else:
            notes = pitched_notes(track, part, tick)
        notes = audible_events(notes, track, mono)
        if not notes:
            continue
        gain = min(3, .94/max(np.max(np.abs(stems[part])),.001))
        sf.write(folder/(part+".wav"), stems[part]*gain, RATE, subtype="PCM_16")
        result["parts"].append(dict(id=part, name=name, notes=notes, weak=relative<.12))
    if not result["parts"]:
        raise ValueError("No clear notes or beats found. Try a louder or longer passage.")
    progress(98, "Preparing the score")
    return result
