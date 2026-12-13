# Cadence

Turn a recording into editable sheet music on Windows or Mac. Listen to an isolated part, slow down a difficult passage, loop a few bars and print the score. The app includes its audio tools and models. Transcription runs locally.

[Download the Windows installer](https://github.com/evgenyguy/Cadence/releases/latest/download/Cadence-Setup-x64.exe) · [Download for Apple silicon](https://github.com/evgenyguy/Cadence/releases/latest/download/Cadence-Mac-Apple-Silicon.zip) · [All releases and checksums](https://github.com/evgenyguy/Cadence/releases)

![Cadence displaying the score, chords, waveform and instrument parts of the included Harbor Lights demo](docs/studio.png)

## Install

- Windows 11 or Windows 10 version 22H2 on 64-bit Intel or AMD. Run `Cadence-Setup-x64.exe` and open Cadence from Start. Allow about 1 GB for installation plus space for working audio. The app needs .NET Framework 4.8 or later. Setup offers to download Microsoft Edge WebView2 if missing. Uninstall through Windows Settings before installing another build.
- Apple silicon Mac running macOS 14 or newer. Unzip `Cadence-Mac-Apple-Silicon.zip`, move Cadence to Applications and open it.

The Windows installer lacks a publisher signature. The Mac app has an ad hoc signature and has not been notarized by Apple. Your computer may warn you or block launch. Download from this repository and check the SHA-256 values on the release page.

## Play and transcribe

1. Start with the built-in Harbor Lights recording. Press Play, then select Bass or Drums to hear that part and follow its staff. Full score restores the mix.
2. Choose Open audio or drag a recording into the app. WAV, MP3, M4A, AAC, FLAC, AIFF and Ogg have been tested. Files can be up to 15 minutes and 512 MB.
3. To record, choose Microphone or system audio. Grant the relevant recording permission if prompted. System audio can include sounds from other apps and notifications. No video is saved. Protected playback may be silent.
4. The meter and strongest pitch update during capture. Choose Stop and transcribe for full analysis. Long recordings can take several minutes.
5. Click a bar to jump to it. Choose Loop bar and Shift-click another bar to extend the loop. Use Follow to keep the playing measure in view. Click the waveform to seek, or slow down playback to check a passage.
6. Use Adjust to correct the title, tempo, key signature, meter, first beat or chords. The first beat sets where the printed score begins. The key signature changes spelling without transposing the song. Select a part and choose Edit notes to add, remove or change notes. The editor and MIDI use sounding pitches. Guitar and bass appear an octave higher on the staff.
7. Save project writes a portable `.cadence` file with the score, the mix and separated audio. Use Open project to continue on either platform. Share these files only if you intend to share their audio. Save before quitting or opening another song.
8. Print the full score or a part. Export to PDF for A4 paper, MusicXML for notation software, MIDI for estimated event timing or WAV for the mix or selected part. Editing notes does not change the audio.

The app works on one song at a time. Original files stay unchanged. Temporary session files can remain after a crash or forced shutdown.

## What to expect

Treat the output as a first draft. Cadence estimates up to six groups covering vocals, piano, guitar, bass, drums and Other. Similar sounds may share one part. Quiet parts may be missed. Two staves within Other show different ranges of the same mixed audio.

The engine estimates one pulse and key per song, with major and minor triads. The score starts in 4/4, adjustable from 2/4 to 7/4. Printed rhythm is rounded to sixteenth notes. Check triplets, tempo changes, pickups, sustained notes and overlapping voices carefully. Drums approximate kick, snare and hi-hat. The live pitch may be an overtone.

Harbor Lights is an original synthetic demo. The score was generated from the mix, and the piano and lead were grouped into Other. This checks timing and harmony on a known recording. It does not measure accuracy on real singers or commercial tracks.

## Development

The Mac host uses Swift and WKWebView. The Windows host uses C#, WinForms, WebView2 and WASAPI. Both load the same UI from a private loopback service on 127.0.0.1 with a random session path.

Build on an Apple silicon Mac with Python 3.12 and the Xcode command line tools. Run the Mac build to prepare the project environment and build the app. Use a fresh checkout for distribution.

```sh
./build_mac.sh build/mac/Cadence.app
.venv/bin/python -B -m unittest discover -s tests -v
```

To cross-build the Windows installer, install the .NET 8 SDK and NSIS 3 with `dotnet` and `makensis` on PATH. The script checks the hashes of the Windows runtime, wheels, NuGet packages, model files and Microsoft bootstrapper. If Microsoft rotates the bootstrapper, verify its Microsoft signature before updating the pinned digest.

```sh
./build_windows.sh
```

The installer is written to `output/windows/Cadence-Setup-x64.exe`. The manual Windows installer check workflow accepts a release tag and the expected SHA-256 digest. It exercises setup, launch, analysis, exports, project round-trip and removal on a fresh Windows runner.

Run `.venv/bin/python -m tests.long_mix` for a longer synthetic vocal test. The optional interface test in `tests/browser_check.py` needs Playwright and Chromium. Use `CADENCE_TEST_BROWSER` for an existing Chromium executable.

## Components

The engine uses [Demucs](https://github.com/facebookresearch/demucs) for six-source separation, [Basic Pitch](https://github.com/spotify/basic-pitch) with ONNX Runtime, NumPy and SciPy for rhythm and chord analysis, [Verovio](https://www.verovio.org/) for music engraving, resvg for page rendering and ReportLab for PDF export. [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) supplies [FFmpeg](https://ffmpeg.org/download.html). Windows audio uses [NAudio](https://github.com/naudio/NAudio). See the notices in models, the bundled runtime packages and the Windows Notices folder.
