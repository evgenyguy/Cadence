using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading;
using NAudio.CoreAudioApi;
using NAudio.Dsp;
using NAudio.Wave;

namespace Cadence
{
    // One private WAV per recording. All callbacks check the session that
    // originated them, so a late packet cannot enter a subsequent take.
    internal sealed class Recorder : IDisposable
    {
        const int Rate = 48000;
        const int Limit = 899;
        readonly object gate = new object();
        readonly Action<object> emit;
        readonly Func<string, string, IWaveIn> open;
        readonly Func<double> testClock;
        Take current;
        volatile bool disposed;

        sealed class Take
        {
            internal IWaveIn Input;
            internal WaveFileWriter Writer;
            internal string FileName;
            internal bool Discard, Stopping, HeardSignal;
            internal int FrameBytes, Frames;
            internal double LastPacket;
            internal Timer Clock;
            internal readonly Stopwatch Elapsed = new Stopwatch();
            internal readonly Meter Preview = new Meter();
        }

        public Recorder(Action<object> emit) : this(emit, OpenDevice) { }

        // Injectable capture source for tests that never open a real device.
        internal Recorder(Action<object> emit, Func<string, string, IWaveIn> open, Func<double> testClock = null)
        {
            this.emit = emit;
            this.open = open;
            this.testClock = testClock;
        }

        double Seconds(Take take) => testClock?.Invoke() ?? take.Elapsed.Elapsed.TotalSeconds;

        static DataFlow Flow(string source)
        {
            if (source == "mic") return DataFlow.Capture;
            if (source == "system") return DataFlow.Render;
            throw new ArgumentException("Choose a microphone or system audio.");
        }

        public IEnumerable<object> Devices(string source)
        {
            var result = new List<object>();
            using var devices = new MMDeviceEnumerator();
            foreach (var device in devices.EnumerateAudioEndPoints(Flow(source), DeviceState.Active))
            {
                using (device)
                {
                    result.Add(new { id = device.ID, name = device.FriendlyName });
                }
            }
            return result;
        }

        static IWaveIn OpenDevice(string source, string deviceId)
        {
            var flow = Flow(source);
            using var devices = new MMDeviceEnumerator();
            using var device = String.IsNullOrEmpty(deviceId)
                ? devices.GetDefaultAudioEndpoint(flow, source == "mic" ? Role.Console : Role.Multimedia)
                : devices.GetDevice(deviceId);
            if (device.DataFlow != flow || device.State != DeviceState.Active)
                throw new InvalidOperationException("The selected audio device is unavailable.");
            if (source == "mic") return new WasapiCapture(device);
            return new WasapiLoopbackCapture(device);
        }

        public void Start(string source, string deviceId, string wavPath)
        {
            var take = new Take();
            lock (gate)
            {
                if (disposed) return;
                if (current != null)
                {
                    emit(new { type = "error", message = "A recording is already in progress." });
                    return;
                }
                current = take;
            }

            try
            {
                int channels = Flow(source) == DataFlow.Capture ? 1 : 2;
                take.Input = open(source, deviceId);
                // Shared-mode WASAPI performs format conversion. Keep both
                // speaker channels in the file and mix only the live preview.
                var format = new WaveFormat(Rate, 16, channels);
                take.Input.WaveFormat = format;
                take.FrameBytes = format.BlockAlign;
                var stream = new FileStream(wavPath, FileMode.CreateNew, FileAccess.Write, FileShare.None);
                take.FileName = wavPath;
                try { take.Writer = new WaveFileWriter(stream, format); }
                catch { stream.Dispose(); throw; }
                take.Input.DataAvailable += Data;
                take.Input.RecordingStopped += Stopped;
                take.Clock = new Timer(Tick, take, Timeout.Infinite, Timeout.Infinite);
                take.Elapsed.Start();
                take.Input.StartRecording();
                lock (gate)
                {
                    if (current == take && !take.Stopping) take.Clock.Change(0, 100);
                }
            }
            catch (Exception error)
            {
                string advice = source == "mic"
                    ? "Check your microphone and allow desktop apps to use it in Windows microphone privacy settings."
                    : "Select an active playback device in Windows Sound settings.";
                Finish(take, advice + " " + error.Message);
            }
        }

        void Data(object sender, WaveInEventArgs args)
        {
            if (args.BytesRecorded == 0) return;
            // Exceptions here are caught by WASAPI and reported in RecordingStopped.
            lock (gate)
            {
                Take take = current;
                if (take == null || take.Input != sender || take.Stopping) return;
                int count = args.BytesRecorded / take.FrameBytes;
                double now = Seconds(take);
                // A loopback endpoint may stop delivering packets when the
                // player pauses. Preserve rests between packets, without
                // recording minutes of empty audio before playback starts.
                if (take.Frames > 0 && now - take.LastPacket > 0.20)
                {
                    int gap = (int)(Math.Min(Limit, now - take.LastPacket) * Rate) - count;
                    int remaining = Math.Min(gap, Limit * Rate - take.Frames);
                    while (remaining > 0)
                    {
                        int frames = Math.Min(remaining, Silence.Length / take.FrameBytes);
                        take.Writer.Write(Silence, 0, frames * take.FrameBytes);
                        take.Frames += frames;
                        remaining -= frames;
                    }
                }
                take.LastPacket = now;
                count = Math.Min(count, Limit * Rate - take.Frames);
                take.Writer.Write(args.Buffer, 0, count * take.FrameBytes);
                take.HeardSignal |= take.Preview.Push(args.Buffer, count, take.FrameBytes);
                take.Frames += count;
            }
        }
        static readonly byte[] Silence = new byte[32768];

        // The UI clock and time limit are independent of data callbacks.
        // Loopback can have no packets at all when the speakers are idle.
        void Tick(object state)
        {
            var take = (Take)state;
            object update = null;
            lock (gate)
            {
                if (current != take || take.Stopping || disposed) return;
                double seconds = Seconds(take);
                if (seconds < Limit && take.Frames < Limit * Rate)
                {
                    var (level, note) = take.Preview.Read();
                    update = new { type = "level", level, seconds, note };
                }
            }
            if (update == null) RequestStop(take, false);
            else if (!disposed) emit(update);
        }

        public void Stop(bool discard)
        {
            Take take;
            lock (gate) take = current;
            if (take != null) RequestStop(take, discard);
        }

        void RequestStop(Take take, bool discard)
        {
            lock (gate)
            {
                if (take != current) return;
                take.Discard |= discard;
                if (take.Stopping) return;
                take.Stopping = true;
                take.Clock?.Dispose();
            }
            try { take.Input.StopRecording(); }
            catch (Exception error) { Finish(take, error.Message); }
        }

        void Stopped(object sender, StoppedEventArgs args)
        {
            Take take;
            lock (gate)
            {
                take = current;
                if (take == null || take.Input != sender) return;
            }
            Finish(take, args.Exception?.Message);
        }

        void Finish(Take take, string error)
        {
            lock (gate)
            {
                if (current != take) return;
                current = null;
                take.Clock?.Dispose();
                if (take.Input != null)
                {
                    take.Input.DataAvailable -= Data;
                    take.Input.RecordingStopped -= Stopped;
                }
            }
            // Dispose may join the WASAPI thread, so never hold gate here.
            try { take.Input?.Dispose(); }
            catch (Exception ex) { error ??= ex.Message; }
            try { take.Writer?.Dispose(); }
            catch (Exception ex) { error ??= ex.Message; }
            if (!take.HeardSignal)
                error ??= "No audio was detected. Check the selected device and try again.";
            else if (take.Frames < Rate)
                error ??= "Record at least one second of music.";
            if (take.FileName != null && (take.Discard || error != null))
            {
                try { File.Delete(take.FileName); }
                catch (Exception ex) { error = ex.Message; take.Discard = false; }
            }
            if (disposed) return;
            if (take.Discard) emit(new { type = "discarded" });
            else if (error != null) emit(new { type = "error", message = error });
            else emit(new { type = "recorded" });
        }

        public void Dispose()
        {
            Take take;
            lock (gate)
            {
                disposed = true;
                take = current;
                if (take != null) take.Discard = true;
            }
            if (take != null) Finish(take, null);
        }

        // Estimate the strongest frequency in the last 100 ms. This is a
        // listening aid only. The score uses the separate transcription model.
        sealed class Meter
        {
            const int Size = 8192;
            readonly float[] samples = new float[Rate / 10];
            readonly Complex[] bins = new Complex[Size];
            int next, pending;
            static readonly string[] Names = { "C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B" };

            internal bool Push(byte[] bytes, int frames, int stride)
            {
                bool heard = false;
                for (int index = 0; index < frames * stride; index += stride)
                {
                    int left = BitConverter.ToInt16(bytes, index);
                    int right = stride == 2 ? left : BitConverter.ToInt16(bytes, index + 2);
                    heard |= Math.Abs(left) > 3 || Math.Abs(right) > 3;
                    samples[next] = (left + right) / 65536f;
                    next = (next + 1) % samples.Length;
                }
                pending += frames;
                return heard;
            }

            internal (double, string) Read()
            {
                if (pending == 0)
                {
                    Array.Clear(samples, 0, samples.Length);
                    return (0, "");
                }
                pending = 0;
                Array.Clear(bins, 0, Size);
                double sum = 0;
                for (int i = 0; i < samples.Length; i++)
                {
                    float sample = samples[(next + i) % samples.Length];
                    sum += sample * sample;
                    bins[i].X = (float)(sample * FastFourierTransform.HannWindow(i, samples.Length));
                }
                double rms = Math.Sqrt(sum / samples.Length);
                if (rms <= 0.001) return (0, "");
                double level = Math.Min(1, 1 + Math.Log10(rms) / 3);
                FastFourierTransform.FFT(true, 13, bins);
                double Power(int i) => bins[i].X * bins[i].X + bins[i].Y * bins[i].Y;
                int peak = 38 * Size / Rate;
                double total = 0;
                for (int i = peak; i < 2000 * Size / Rate; i++)
                {
                    total += Power(i);
                    if (Power(i) > Power(peak)) peak = i;
                }
                if (Power(peak) <= 0.035 * total) return (level, "");
                double a = Math.Log(Math.Max(Power(peak - 1), 1e-18));
                double b = Math.Log(Power(peak));
                double c = Math.Log(Math.Max(Power(peak + 1), 1e-18));
                double shift = 0.5 * (a - c) / Math.Min(-1e-9, a - 2 * b + c);
                double hz = (peak + Math.Max(-0.5, Math.Min(0.5, shift))) * Rate / Size;
                int midi = (int)Math.Round(69 + 12 * Math.Log(hz / 440, 2));
                return (level, Names[midi % 12] + (midi / 12 - 1));
            }
        }
    }
}
