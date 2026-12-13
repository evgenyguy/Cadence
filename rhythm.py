"""Offline estimates of a fixed pulse, major/minor harmony and drum hits.

Audio is mono, floating point, nominally at 22,050 Hz. All times are seconds.
A beat here is a pulse. A recording alone can be ambiguous by a factor of two.
"""

import numpy as np
from scipy import fft, ndimage, signal


_NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_HOP = 128


def _spectra(audio, length, hop, nfft):
    """Yield short blocks to bound peak memory on long recordings."""
    pad = length // 2
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(audio, pad), length)[::hop]
    window = np.hanning(length).astype(np.float32)
    for start in range(0, len(frames), 192):
        yield np.abs(fft.rfft(frames[start:start + 192] * window, nfft, axis=1))


def _percussion_bands(audio, sr):
    # Separate low drum body, snare wires and cymbals while retaining midrange
    # note attacks. RMS per band also lets us distinguish a tail from a new hit.
    freq = fft.rfftfreq(1024, 1 / sr)
    bounds = np.searchsorted(freq, (28, 126, 405, 1800, 5900, sr / 2))
    blocks = []
    for spectrum in _spectra(audio, 1024, _HOP, 1024):
        power = spectrum * spectrum
        blocks.append(np.stack([np.sqrt(np.sum(power[:, i:j], axis=1))
                                for i, j in zip(bounds, bounds[1:])], axis=1))
    return np.concatenate(blocks) / 512


def _tempo(bands, rate):
    """Autocorrelation of attacks, then fit a fractional period and phase."""
    if len(bands) < rate * 1.2:
        return 0.0, 0.0
    # A short baseline removes sustained notes. Use a small floor to avoid
    # giving nearly silent frequency bands the same vote as the main rhythm.
    scale = np.maximum(np.percentile(bands, 99.5, axis=0), bands.max() * 0.055)
    levels = np.sqrt(bands / np.maximum(scale, 1e-7))
    rise = np.maximum(0, levels - np.pad(levels, ((3, 0), (0, 0)))[:-3])
    strength = rise @ np.array([1.25, 0.8, 0.65, 1.1, 0.85])
    strength = ndimage.gaussian_filter1d(strength, rate * 0.009)
    strength -= ndimage.uniform_filter1d(strength, round(rate * 0.15))
    strength = np.maximum(strength, 0)
    peaks = signal.find_peaks(np.pad(strength, 1), distance=rate * 0.072,
                              height=0.13 * strength.max())[0] - 1
    if len(peaks) < 3 or strength.max() < 0.05:
        return 0.0, 0.0

    # Check the first few multiples of a candidate pulse. A very broad prior
    # breaks half/double-time ties in favor of typical walking tempi.
    acf = signal.correlate(strength, strength, mode="full", method="fft")[len(strength) - 1:]
    acf = ndimage.gaussian_filter1d(acf, rate * 0.014)
    acf /= max(acf[0], 1e-9)
    bpm = np.arange(48, 216.01, 0.05)
    lag = 60 * rate / bpm
    scores = np.zeros_like(lag)
    for multiple, weight in enumerate((0.57, 0.24, 0.12, 0.07), 1):
        scores += weight * np.interp(multiple * lag, np.arange(len(acf)), acf, right=0)
    scores *= np.exp(-0.26 * np.log2(bpm / 110) ** 2)
    best = scores.argmax()
    if scores[best] < 0.095:
        return 0.0, 0.0

    # Refine against longer intervals to keep the grid aligned through a song.
    # Weight later lags less, since live players can drift away from the pulse.
    period = lag[best]
    span = np.arange(len(acf))
    periods = np.linspace(0.98 * period, 1.02 * period, 801)
    fit = np.zeros_like(periods)
    for k in range(1, min(65, int(len(acf) * 0.7 / period) + 1)):
        fit += np.interp(periods * k, span, acf, right=0) / np.sqrt(k)
    if fit.max() > 0:
        period = periods[fit.argmax()]
    tempo = round(60 * rate / period, 3)
    # Remove numerical jitter near a whole tempo only when the change moves
    # the final beat by less than 10 ms, even on a full-length recording.
    if abs(tempo - round(tempo)) * len(strength) / (rate * tempo) < 0.01:
        tempo = float(round(tempo))
        period = 60 * rate / tempo
    # Fold the attack strength into a single beat. A little circular smoothing
    # absorbs the ~10 ms uncertainty of the onset detector at either endpoint.
    phases = np.rint(128 * np.arange(len(strength)) / period).astype(int) % 128
    profile = np.bincount(phases, weights=strength, minlength=128)
    phase = ndimage.gaussian_filter1d(profile, 4, mode="wrap").argmax() / 128
    offset = phase * period / rate
    if min(offset, (1 - phase) * period / rate) < 0.024:
        offset = 0.0
    return float(tempo), float(offset)


def _chroma(audio, sr):
    # Pick local peaks and interpolate their frequencies. This prevents each
    # bass note from bleeding across several adjacent pitch classes.
    hop, nfft = 1024, 8192
    features, bass, levels = [], [], []
    for frames in _spectra(audio, 4096, hop, nfft):
        frames = frames[:, :round(2200 * nfft / sr)]
        level = frames.max(axis=1)
        middle = frames[:, 1:-1]
        i, j = np.nonzero((middle > frames[:, :-2]) & (middle >= frames[:, 2:]) &
                          (middle > 0.035 * level[:, None]))
        j += 1
        lo, peak, hi = frames[i, j - 1], frames[i, j], frames[i, j + 1]
        freq = (j + 0.5 * (hi - lo) / np.maximum(2 * peak - lo - hi, 1e-10)) * sr / nfft
        midi = 69 + 12 * np.log2(freq / 440)
        pitch = np.rint(midi).astype(int)
        # Downweight broad/noisy peaks, out-of-tune energy, and high overtones.
        weight = np.power(peak, 0.68) * np.exp(-5.0 * (midi - pitch) ** 2)
        weight *= (freq >= 38) / np.maximum(1, freq / 720)
        bins = i * 12 + pitch % 12
        for target, weights in ((features, weight), (bass, weight * (freq < 155))):
            target.append(np.bincount(bins, weights=weights, minlength=len(level) * 12).reshape(-1, 12))
        levels.append(level)
    chroma = np.concatenate(features)
    bass = np.concatenate(bass)
    levels = np.concatenate(levels)
    floor = max(0.012 * levels.max(), 0.005)
    confidence = np.clip((levels - floor) / (8 * floor), 0, 1)
    for matrix in (chroma, bass):
        matrix *= (confidence / np.maximum(matrix.sum(axis=1), 1e-9))[:, None]
    return chroma, bass, hop / sr


def _rotations(major, minor):
    return np.array([np.roll(base, root) for base in (major, minor) for root in range(12)])


_TRIADS = _rotations([1, 0, 0, 0, 0.90, 0, 0, 0.83, 0, 0, 0, 0],
                     [1, 0, 0, 0.90, 0, 0, 0, 0.83, 0, 0, 0, 0])
# Krumhansl-Kessler pitch profiles ordered by semitone from the tonic.
_KEYS = _rotations([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
                   [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def _key(chroma, path):
    if not np.any(path < 24):
        return "Unknown"
    profile = chroma.mean(axis=0)
    profile -= profile.mean()
    centered = _KEYS - _KEYS.mean(axis=1, keepdims=True)
    score = centered @ profile / np.maximum(np.linalg.norm(centered, axis=1) * np.linalg.norm(profile), 1e-8)
    known = path[path < 24]
    score += 0.24 * np.bincount(known, minlength=24) / len(known)
    score[known[-1]] += 0.07
    best = int(score.argmax())
    if score[best] < 0.4:
        return "Unknown"
    return _NAMES[best % 12] + (" major" if best < 12 else " minor")


def _harmony(audio, sr, bpm, offset):
    chroma, bass, step = _chroma(audio, sr)
    period = 60 / bpm if bpm else 0.5
    starts = np.arange(offset, len(audio) / sr, period)
    if not len(starts) or starts[0] > 0.25 * period:
        starts = np.r_[0, starts]
    else:
        starts[0] = 0
    bounds = np.minimum(np.rint(starts / step).astype(int), len(chroma) - 1)
    bounds = np.r_[bounds, len(chroma)]

    def average(matrix):
        sums = np.vstack([np.zeros(12), matrix.cumsum(axis=0)])
        return np.diff(sums[bounds], axis=0) / np.maximum(1, np.diff(bounds))[:, None]

    notes = average(chroma)
    lows = average(bass)
    # Cosine similarity to each major and minor triad, with a root-in-bass
    # bonus. Require evidence of multiple notes before declaring a chord.
    normalized = notes / np.maximum(np.linalg.norm(notes, axis=1, keepdims=True), 1e-8)
    score = normalized @ _TRIADS.T / np.linalg.norm(_TRIADS[0])
    score += 0.125 * np.tile(lows, (1, 2))
    energy = notes.sum(axis=1)
    weak = (energy < 0.1) | (np.sort(notes, axis=1)[:, -2] < 0.09 * energy)
    score[weak] *= 0.36
    score = np.column_stack([score, np.full(len(score), 0.70)])
    # Viterbi smoothing suppresses short chord changes caused by passing notes.
    penalty = 0.16 * (1 - np.eye(25))
    previous = np.zeros(score.shape, dtype=int)
    for i in range(1, len(score)):
        candidates = score[i - 1, :, None] - penalty
        previous[i] = candidates.argmax(axis=0)
        score[i] += candidates.max(axis=0)
    path = np.empty(len(score), dtype=int)
    path[-1] = score[-1].argmax()
    for i in range(len(path) - 1, 0, -1):
        path[i - 1] = previous[i, path[i]]

    changes = []
    if np.any(path < 24):
        for i in np.flatnonzero(np.r_[True, path[1:] != path[:-1]]):
            chord = path[i]
            name = "N" if chord == 24 else _NAMES[chord % 12] + ("m" if chord >= 12 else "")
            changes.append({"time": round(float(starts[i]), 4), "name": name})
    return changes, _key(chroma, path)


def analyze_mix(audio, sr):
    """Estimate a beat grid and a sequence of simple triads, including rests."""
    audio = np.asarray(audio, dtype=np.float32)
    if len(audio) < 0.09 * sr or np.max(np.abs(audio)) < 1e-5:
        return {"bpm": 0.0, "offset": 0.0, "chords": [], "key": "Unknown"}
    bpm, offset = _tempo(_percussion_bands(audio, sr), sr / _HOP)
    chords, key = _harmony(audio, sr, bpm, offset)
    return {"bpm": bpm, "offset": offset, "chords": chords, "key": key}


def drum_notes(audio, sr, bpm):
    """Estimate kick, snare and hi-hat attacks, preferably on isolated drums.

    Pitches are General MIDI percussion keys. Durations are playback gates,
    not estimates of how long the recorded drum continues ringing.
    """
    audio = np.asarray(audio, dtype=np.float32)
    if len(audio) < 0.025 * sr or np.max(np.abs(audio)) < 1e-5:
        return []
    bands = _percussion_bands(audio, sr)
    rate = sr / _HOP
    seconds = len(audio) / sr
    beat = 60 / bpm if bpm > 0 else 0.5
    hits = []
    peak_level = bands.max()
    for col, pitch, gate, latency in ((0, 36, 0.23, 0.018), (3, 38, 0.22, 0.006),
                                      (4, 42, 0.12, 0.004)):
        envelope = bands[:, col]
        reference = max(np.percentile(envelope, 99.7), envelope.max() * 0.45)
        if reference < 0.022 * peak_level:
            continue
        # Look for a fast rise above the local baseline. Using independent
        # bands permits simultaneous hits without requiring a quantized grid.
        before = np.pad(envelope, (6, 0))[:-6]
        rise = np.maximum(0, envelope - before)
        gap = min(beat * 0.31, 0.13) if pitch == 36 else min(beat / 5, 0.085)
        peaks = signal.find_peaks(np.pad(rise, 1), height=reference * 0.22,
                                  prominence=reference * 0.13,
                                  distance=max(1, rate * gap))[0] - 1
        for i in peaks:
            lo, body, mid, wire, air = bands[max(0, i - 3):i + 5].max(axis=0)
            tail = envelope[min(len(envelope) - 1, i + 15)]
            if pitch == 36 and (lo < 0.42 * body or lo < 0.55 * air or tail > lo * 0.8):
                continue
            if pitch == 38 and (wire < 0.5 * air or wire < 0.29 * mid or wire < lo * 0.16):
                continue
            if pitch == 42 and (air < 1.4 * wire or air < 0.05 * mid):
                continue
            if tail > 0.84 * envelope[i]:
                continue
            start = max(0.0, i / rate - latency)
            velocity = int(np.clip(110 * np.sqrt(rise[i] / reference), 1, 127))
            hits.append({"start": round(float(start), 4),
                         "end": round(float(min(seconds, start + gate * beat)), 4),
                         "pitch": pitch, "velocity": velocity})
    return sorted(hits, key=lambda hit: (hit["start"], hit["pitch"]))
