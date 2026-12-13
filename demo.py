"""Generate Harbor Lights, an original eight-bar instrumental demo."""

import numpy as np
import soundfile as sf
from scipy import signal


SR = 44100
BEAT = 60 / 100
BAR = 4 * BEAT

# Bass root, piano voicing, and melody (beat, MIDI pitch, duration in beats).
# The progression is C G Am F | C Dm G C.
_SCORE = (
    (36, (60, 64, 67), ((0, 76, 0.85), (1, 79, 0.4), (1.5, 81, 0.7), (2.5, 79, 1.25))),
    (43, (59, 62, 67), ((0, 74, 1.25), (1.5, 71, 0.45), (2, 74, 1), (3.5, 76, 0.4))),
    (45, (57, 60, 64), ((0, 76, 0.9), (1, 72, 0.4), (1.5, 76, 0.8), (2.5, 81, 1.2))),
    (41, (57, 60, 65), ((0, 77, 1.6), (2, 76, 0.4), (2.5, 72, 0.8), (3.5, 74, 0.35))),
    (36, (55, 60, 64), ((0, 76, 0.85), (1, 79, 0.4), (1.5, 81, 0.75), (2.5, 84, 1.2))),
    (38, (57, 62, 65), ((0, 81, 1.2), (1.5, 77, 0.45), (2, 74, 1.45), (3.5, 76, 0.4))),
    (43, (59, 62, 67), ((0, 79, 0.9), (1, 77, 0.45), (1.5, 74, 0.9), (2.5, 71, 1.25))),
    (36, (60, 64, 67), ((0, 72, 3.75),)),
)


def _time(duration):
    return np.arange(round(duration * SR)) / SR


def _tone(voice, pitch, length):
    release = {"piano": 0.085, "lead": 0.09, "bass": 0.03}[voice]
    t = _time(length + 6 * release)
    freq = 440 * 2 ** ((pitch - 69) / 12)
    phase = 2 * np.pi * freq * t
    if voice == "piano":
        # Slightly stretched partials with two beating strings.
        x = 0
        for h, level in enumerate((1, 0.49, 0.21, 0.09, 0.17, 0.09, 0.03, 0.04), 1):
            p = phase * h * (1 + 0.0001 * h * h)
            x += level * (0.58 * np.sin(p) + 0.42 * np.sin(p * 1.0016)) * np.exp(-t * (1 + 0.55 * h))
        attack = 0.002
    elif voice == "bass":
        p = phase + 0.12 * (1 - np.exp(-t * 35))
        x = (np.sin(p) + 0.45 * np.sin(p * 2) + 0.12 * np.sin(p * 3)) * np.exp(-t * 1.4)
        x += 0.15 * np.sin(p * 5) * np.exp(-t * 25)
        attack = 0.004
    else:
        # Rounded mallet sound with a little vibrato and a short bright attack.
        p = phase + 0.24 * np.sin(2 * np.pi * t * 5.2) * (1 - np.exp(-5 * t))
        x = np.sin(p + 0.48 * np.sin(p * 2) * np.exp(-t * 6)) * np.exp(-t * 1.18)
        x += 0.21 * np.sin(p * 2.002) * np.exp(-t * 2.6)
        x += 0.14 * np.sin(p * 3.98) * np.exp(-t * 20)
        attack = 0.003
    return x * (1 - np.exp(-t / attack)) * np.exp(-np.maximum(t - length, 0) / release)


def _kit(sound, rng):
    t = _time({"kick": 0.46, "snare": 0.36, "hat": 0.15, "open": 0.38}[sound])
    noise = rng.standard_normal(t.size)
    if sound == "kick":
        p = 2 * np.pi * (53 * t + 2.7 * (1 - np.exp(-65 * t)))
        x = np.sin(p) * np.exp(-t * 13) + 0.18 * noise * np.exp(-t * 240)
    elif sound == "snare":
        wire = signal.sosfilt(signal.butter(2, (1150, 9700), "bandpass", fs=SR, output="sos"), noise)
        x = (np.sin(2 * np.pi * 189 * t) + 0.42 * np.sin(2 * np.pi * 326 * t)) * np.exp(-t * 28)
        x += 0.91 * wire * np.exp(-t * 16)
    else:
        metal = signal.sosfilt(signal.butter(4, (6400, 13800), "bandpass", fs=SR, output="sos"), noise)
        x = metal * np.exp(-t * (14 if sound == "open" else 49))
    return x * (1 - np.exp(-t * 2200))


def write_demo(path):
    """Write a deterministic stereo PCM WAV spanning exactly eight bars."""
    rng = np.random.default_rng(249)
    music = np.zeros((round(8 * BAR * SR), 2))
    rhythm = np.zeros_like(music)

    def place(track, start, wave, volume, pan=0):
        first = round(start * SR)
        target = track[first:first + wave.size]
        target += wave[:len(target), None] * volume * np.sqrt([1 - pan, 1 + pan])

    for i, (root, chord, melody) in enumerate(_SCORE):
        bar = i * BAR
        last = i == len(_SCORE) - 1
        piano = [(0, 1.86, 1), (2, 1.8, 0.55)] if last else [(0, 1.36, 1), (1.5, 0.42, 0.57), (2, 1.7, 0.8)]
        for step, length, level in piano:
            for j, pitch in enumerate(chord):
                place(music, bar + step * BEAT + j * 0.008, _tone("piano", pitch, length * BEAT),
                      0.102 * level, -0.44 + j * 0.19)
        bass = [(0, root, 3.7)] if last else [(0, root, 1.35), (1.5, root + 7, 0.4),
                                             (2, root, 1.14), (3.5, root + 12, 0.39)]
        for step, pitch, length in bass:
            place(rhythm, bar + step * BEAT, _tone("bass", pitch, length * BEAT), 0.21)
        for step, pitch, length in melody:
            place(music, bar + step * BEAT, _tone("lead", pitch, length * BEAT), 0.125, 0.23)
        for step in ([0] if last else [0, 2, 2.75] if i in (1, 5) else [0, 2]):
            place(rhythm, bar + step * BEAT, _kit("kick", rng), 0.42 if step % 1 == 0 else 0.26)
        if last:
            place(rhythm, bar, _kit("open", rng), 0.15, 0.37)
            continue
        for step in ([1, 3, 3.5, 3.75] if i == 6 else [1, 3]):
            place(rhythm, bar + step * BEAT + 0.005, _kit("snare", rng), 0.21 if step % 1 == 0 else 0.12, -0.09)
        for j in range(8):
            sound = "open" if i in (1, 3, 5) and j == 7 else "hat"
            place(rhythm, bar + j * BEAT / 2, _kit(sound, rng), 0.077 if j % 2 else 0.115, 0.47)

    # Early reflections and a short diffuse stereo tail on the pitched voices.
    t = _time(0.52)
    for channel in range(2):
        impulse = rng.standard_normal(t.size) * np.exp(-t * 10)
        impulse[:round(0.025 * SR)] = 0
        impulse *= 0.145 / np.linalg.norm(impulse)
        rhythm[:, channel] += signal.fftconvolve(music[:, channel], impulse)[:len(music)]
    mix = np.tanh(1.46 * (music + rhythm))
    mix[-SR // 3:] *= np.linspace(1, 0, SR // 3)[:, None]
    sf.write(path, mix * (0.92 / np.max(np.abs(mix))), SR, format="WAV", subtype="PCM_16")
