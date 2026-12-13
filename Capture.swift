import Accelerate
import AVFoundation
import ScreenCaptureKit

// One recorder per window. Permission requests never run at app launch.
@MainActor
final class Recorder: NSObject {
    private var capture: AudioCapture?
    private var stopping: ((String?) -> Void)?

    func start(source: String, url: URL,
               onLevel: @escaping (Double, Double, String) -> Void,
               onError: @escaping (String) -> Void) {
        guard capture == nil else { return onError("A recording is already in progress.") }
        guard source == "mic" || source == "system" else { return onError("Unknown recording source.") }
        guard url.isFileURL, !FileManager.default.fileExists(atPath: url.path) else {
            return onError("Choose a new file for this recording.")
        }

        let session = AudioCapture(url: url, update: { [weak self] level, seconds, note in
            guard let self, self.capture != nil, self.stopping == nil else { return }
            onLevel(level, seconds, note)
        }, finished: { [weak self] error in
            guard let self else { return }
            let completion = self.stopping
            self.stopping = nil
            self.capture = nil
            if let completion {
                completion(error)
            } else if let error {
                onError(error)
            }
        })
        capture = session
        session.request(source)
    }

    func stop(completion: @escaping (String?) -> Void) {
        guard let capture else { return completion("There is no active recording.") }
        guard stopping == nil else { return completion("Recording is already stopping.") }
        stopping = completion
        capture.stop()
    }

    deinit { capture?.stop() }
}

// Both capture frameworks deliver PCM to the same serial queue. It owns all
// mutable capture state, including start/stop races and the WAV writer.
private final class AudioCapture: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate,
                                  SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let queue = DispatchQueue(label: "music.audio.capture", qos: .userInitiated)
    private let update: @MainActor (Double, Double, String) -> Void
    private let finished: @MainActor (String?) -> Void
    private let writer: WaveWriter
    private var microphone: AVCaptureSession?
    private var observer: NSObjectProtocol?
    private var stream: SCStream?
    private var starting = false
    private var closing = false
    private var errorMessage: String?

    init(url: URL, update: @escaping @MainActor (Double, Double, String) -> Void,
         finished: @escaping @MainActor (String?) -> Void) {
        self.writer = WaveWriter(url: url)
        self.update = update
        self.finished = finished
    }

    func request(_ source: String) {
        if source == "mic" {
            AVCaptureDevice.requestAccess(for: .audio) { [weak self] allowed in
                guard let self else { return }
                self.queue.async {
                    guard !self.closing else { return }
                    guard allowed else {
                        return self.finish("Allow Microphone access in System Settings > Privacy & Security, then try again.")
                    }
                    self.startMic()
                }
            }
        } else {
            SCShareableContent.getExcludingDesktopWindows(true, onScreenWindowsOnly: true) { [weak self] content, _ in
                guard let self else { return }
                let filter = content?.displays.first.map { SCContentFilter(display: $0, excludingWindows: []) }
                self.queue.async {
                    guard !self.closing else { return }
                    guard let filter else {
                        return self.finish("Allow Screen & System Audio Recording in System Settings > Privacy & Security. Then reopen the app and try again.")
                    }
                    self.startSystem(filter)
                }
            }
        }
    }

    private func startMic() {
        let session = AVCaptureSession()
        do {
            guard let device = AVCaptureDevice.default(for: .audio) else {
                return finish("No microphone is connected.")
            }
            let input = try AVCaptureDeviceInput(device: device)
            guard session.canAddInput(input) else { return finish("Cannot open the selected microphone.") }
            session.addInput(input)
            let output = AVCaptureAudioDataOutput()
            output.audioSettings = [
                AVFormatIDKey: kAudioFormatLinearPCM, AVLinearPCMIsFloatKey: true,
                AVLinearPCMBitDepthKey: 32, AVLinearPCMIsBigEndianKey: false,
                AVNumberOfChannelsKey: 1, AVSampleRateKey: 48000
            ]
            output.setSampleBufferDelegate(self, queue: queue)
            guard session.canAddOutput(output) else { return finish("Cannot open microphone audio output.") }
            session.addOutput(output)
            observer = NotificationCenter.default.addObserver(
                forName: AVCaptureSession.runtimeErrorNotification, object: session, queue: nil
            ) { [weak self] notification in
                let message = (notification.userInfo?[AVCaptureSessionErrorKey] as? Error)?.localizedDescription
                self?.stop(message ?? "Microphone recording was interrupted.")
            }
            microphone = session
            session.startRunning()
            guard session.isRunning else { return finish("Could not start the microphone.") }
            DispatchQueue.main.async { self.update(0, 0, "") }
        } catch {
            finish(error.localizedDescription)
        }
    }

    private func startSystem(_ filter: SCContentFilter) {
        // ScreenCaptureKit needs a display filter even for audio-only streams.
        // Register only the audio output. No screen samples enter the app.
        let config = SCStreamConfiguration()
        config.capturesAudio = true
        config.excludesCurrentProcessAudio = true
        config.sampleRate = 48000
        config.channelCount = 2
        config.width = 2
        config.height = 2
        config.minimumFrameInterval = CMTime(value: 1, timescale: 1)
        let source = SCStream(filter: filter, configuration: config, delegate: self)
        do {
            try source.addStreamOutput(self, type: .audio, sampleHandlerQueue: queue)
            stream = source
            starting = true
            source.startCapture { error in
                self.queue.async {
                    self.starting = false
                    if self.closing {
                        self.teardown()
                    } else if let error {
                        self.finish("Mac audio could not start. " + error.localizedDescription)
                    } else {
                        DispatchQueue.main.async { self.update(0, 0, "") }
                    }
                }
            }
        } catch {
            finish(error.localizedDescription)
        }
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        accept(sampleBuffer)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
                of type: SCStreamOutputType) {
        if type == .audio { accept(sampleBuffer) }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        stop("Mac audio stopped. " + error.localizedDescription)
    }

    private func accept(_ sample: CMSampleBuffer) {
        guard !closing, sample.isValid, sample.dataReadiness == .ready, sample.numSamples > 0 else { return }
        do {
            if let (level, seconds, note) = try writer.append(sample) {
                DispatchQueue.main.async { self.update(level, seconds, note) }
            }
        } catch {
            finish("Could not write recording. " + error.localizedDescription)
        }
    }

    func stop(_ error: String? = nil) {
        queue.async { self.finish(error) }
    }

    private func finish(_ message: String? = nil) {
        guard !closing else { return }
        closing = true
        errorMessage = message
        // A premature SCStream.stopCapture can leave a starting stream active.
        if !starting { teardown() }
    }

    private func teardown() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        microphone?.stopRunning()
        microphone = nil
        let empty = writer.close()
        let message = errorMessage ?? (empty ? "No audio was recorded. Check the input and try again." : nil)
        if let source = stream {
            stream = nil
            try? source.removeStreamOutput(self, type: .audio)
            source.stopCapture { _ in
                DispatchQueue.main.async { self.finished(message) }
            }
        } else {
            DispatchQueue.main.async { self.finished(message) }
        }
    }
}

private final class WaveWriter {
    private let url: URL
    private var file: AVAudioFile?
    private var samples: [Float] = []
    private let spectrum = try? vDSP.DiscreteFourierTransform(
        count: 8192, direction: .forward, transformType: .complexComplex, ofType: Float.self
    )

    init(url: URL) { self.url = url }

    func append(_ sample: CMSampleBuffer) throws -> (Double, Double, String)? {
        guard let desc = sample.formatDescription else { throw CocoaError(.fileReadCorruptFile) }
        let format = AVAudioFormat(cmAudioFormatDescription: desc)
        let frames = sample.numSamples
        guard format.commonFormat == .pcmFormatFloat32, format.channelCount > 0,
              format.sampleRate > 0,
              let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(frames)),
              let channels = buffer.floatChannelData else { throw CocoaError(.fileReadUnsupportedScheme) }
        buffer.frameLength = buffer.frameCapacity
        try sample.copyPCMData(fromRange: 0..<frames, into: buffer.mutableAudioBufferList)
        if file == nil {
            file = try AVAudioFile(forWriting: url, settings: [
                AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: format.sampleRate,
                AVNumberOfChannelsKey: Int(format.channelCount), AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsBigEndianKey: false, AVLinearPCMIsFloatKey: false
            ], commonFormat: .pcmFormatFloat32, interleaved: format.isInterleaved)
        }
        guard let file, file.processingFormat.sampleRate == format.sampleRate,
              file.processingFormat.channelCount == format.channelCount,
              file.processingFormat.isInterleaved == format.isInterleaved else {
            throw CocoaError(.fileWriteUnknown)
        }
        try file.write(from: buffer)

        // Use a mono copy just for the preview. Stereo stays intact in the file.
        for i in 0..<frames {
            let index = i * buffer.stride
            let left = channels[0][index]
            samples.append(format.channelCount == 1 ? left : (left + channels[1][index]) * 0.5)
        }
        guard samples.count >= Int(format.sampleRate / 10) else { return nil }
        let rms = Double(vDSP.rootMeanSquare(samples))
        let note = rms > 0.001 ? dominantNote(rate: format.sampleRate) : ""
        samples.removeAll(keepingCapacity: true)
        let level = min(1, max(0, 1 + log10(max(rms, 0.0001)) / 3))
        return (level, Double(file.framePosition) / format.sampleRate, note)
    }

    // Loudest spectral peak, not a transcription of a chord or an instrument.
    private func dominantNote(rate: Double) -> String {
        guard let spectrum else { return "" }
        let count = min(8192, samples.count)
        let window = vDSP.window(ofType: Float.self, usingSequence: .hanningDenormalized,
                                 count: count, isHalfWindow: false)
        var input = vDSP.multiply(window, samples.suffix(count))
        input += [Float](repeating: 0, count: 8192 - count)
        let bins = spectrum.transform(real: input, imaginary: [Float](repeating: 0, count: 8192))
        let power = vDSP.add(vDSP.square(bins.real), vDSP.square(bins.imaginary))
        let hz = rate / 8192
        let low = max(1, Int(38 / hz))
        let high = min(4095, Int(2000 / hz))
        guard low < high,
              let peak = (low..<high).max(by: { power[$0] < power[$1] }),
              power[peak] > 0.035 * vDSP.sum(power[low..<high]) else { return "" }

        let a = log(max(power[peak - 1], 1e-12))
        let b = log(max(power[peak], 1e-12))
        let c = log(max(power[peak + 1], 1e-12))
        let delta = 0.5 * (a - c) / min(-1e-6, a - 2 * b + c)
        let frequency = (Double(peak) + Double(max(-0.5, min(0.5, delta)))) * hz
        let midi = Int((69 + 12 * log2(frequency / 440)).rounded())
        guard (0...127).contains(midi) else { return "" }
        let names = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"]
        return names[midi % 12] + String(midi / 12 - 1)
    }

    func close() -> Bool {
        let empty = (file?.framePosition ?? 0) == 0
        if #available(macOS 15.0, *) { file?.close() }
        file = nil
        return empty
    }
}
