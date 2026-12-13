#if RECORDER_TESTS
// Compile with Recorder.cs, NAudio.Core and NAudio.Wasapi. These tests
// inject a PCM source. They never enumerate or access physical devices.
using System;
using System.IO;
using System.Threading;
using NAudio.Wave;

namespace Cadence
{
    static class RecorderTests
    {
        sealed class Source : IWaveIn
        {
            public event EventHandler<WaveInEventArgs> DataAvailable;
            public event EventHandler<StoppedEventArgs> RecordingStopped;
            public WaveFormat WaveFormat { get; set; }
            public bool Closed;
            public bool FailOnStart;
            public void StartRecording()
            {
                if (FailOnStart) throw new InvalidOperationException("Device unavailable");
            }
            public void StopRecording() => RecordingStopped?.Invoke(this, new StoppedEventArgs(null));
            public void Dispose() => Closed = true;

            public void Send(double hz, double seconds)
            {
                int frames = (int)(WaveFormat.SampleRate * seconds);
                var bytes = new byte[frames * WaveFormat.BlockAlign];
                for (int i = 0; i < frames; i++)
                {
                    double t = (double)i / WaveFormat.SampleRate;
                    short signal = (short)(16000 * Math.Sin(2 * Math.PI * hz * t));
                    int j = i * WaveFormat.BlockAlign;
                    bytes[j] = (byte)signal;
                    bytes[j + 1] = (byte)(signal >> 8);
                    // Leave the right channel silent to check that left and
                    // right remain separate when saved to a stereo WAV.
                }
                DataAvailable?.Invoke(this, new WaveInEventArgs(bytes, bytes.Length));
            }
        }

        static void Check(bool ok, string description)
        {
            if (!ok) throw new Exception("Recording check failed. " + description);
        }

        public static void Main()
        {
            string path = Path.Combine(Path.GetTempPath(), Guid.NewGuid() + ".wav");
            var source = new Source();
            string terminal = "";
            string pitch = "";
            using var heard = new ManualResetEventSlim();
            void Emit(object message)
            {
                var type = message.GetType();
                string name = (string)type.GetProperty("type").GetValue(message);
                if (name != "level") terminal = name;
                else if ((double)type.GetProperty("level").GetValue(message) > 0)
                {
                    pitch = (string)type.GetProperty("note").GetValue(message);
                    heard.Set();
                }
            }

            int seconds = 0;
            using var recorder = new Recorder(Emit, (kind, id) => source, () => Volatile.Read(ref seconds));
            try
            {
                foreach (var test in new[] { ("mic", 440.0, "A4", 1), ("system", 82.4069, "E2", 2) })
                {
                    source = new Source();
                    terminal = "";
                    heard.Reset();
                    recorder.Start(test.Item1, "", path);
                    source.Send(test.Item2, 1);
                    Check(heard.Wait(2000) && pitch == test.Item3, "Pitch " + test.Item3);
                    recorder.Stop(false);
                    Check(terminal == "recorded" && source.Closed, "Commit and release");
                    using (var file = new WaveFileReader(path))
                    {
                        Check(file.SampleCount == 48000, "Sample count");
                        Check(file.WaveFormat.Channels == test.Item4, "Channel count");
                        Check(file.WaveFormat.BitsPerSample == 16, "PCM depth");
                        var bytes = new byte[file.WaveFormat.BlockAlign * 50];
                        Check(file.Read(bytes, 0, bytes.Length) == bytes.Length, "Read WAV");
                        Check(BitConverter.ToInt16(bytes, bytes.Length - file.WaveFormat.BlockAlign) > 0, "Left");
                        if (test.Item4 == 2) Check(BitConverter.ToInt16(bytes, bytes.Length - 2) == 0, "Right");
                    }
                    File.Delete(path);
                }
                source = new Source();
                recorder.Start("system", "selected", path);
                recorder.Stop(false);
                Check(terminal == "error" && !File.Exists(path) && source.Closed, "No packets");
                source = new Source();
                recorder.Start("mic", "", path);
                source.Send(0, 1);
                recorder.Stop(false);
                Check(terminal == "error" && !File.Exists(path) && source.Closed, "Silence");
                source = new Source();
                recorder.Start("system", "", path);
                source.Send(440, 1);
                recorder.Stop(true);
                Check(terminal == "discarded" && !File.Exists(path) && source.Closed, "Discard");
                source = new Source();
                terminal = "";
                Volatile.Write(ref seconds, 0);
                recorder.Start("system", "", path);
                source.Send(440, 1);
                Volatile.Write(ref seconds, 2);
                source.Send(440, 1);
                Volatile.Write(ref seconds, 899);
                Check(SpinWait.SpinUntil(() => Volatile.Read(ref terminal) == "recorded", 2000), "Auto-stop");
                using (var file = new WaveFileReader(path))
                {
                    Check(file.SampleCount == 3 * 48000, "Internal silent gap");
                }
                File.Delete(path);
                source = new Source();
                terminal = "";
                recorder.Start("system", "", path);
                Check(SpinWait.SpinUntil(() => Volatile.Read(ref terminal) == "error", 2000), "Silent auto-stop");
                Check(!File.Exists(path) && source.Closed, "Empty take cleanup");
                Volatile.Write(ref seconds, 0);
                File.WriteAllText(path, "keep");
                source = new Source();
                recorder.Start("mic", "", path);
                Check(source.Closed && File.ReadAllText(path) == "keep", "Preserve existing files");
                File.Delete(path);
                source = new Source { FailOnStart = true };
                recorder.Start("mic", "", path);
                Check(terminal == "error" && !File.Exists(path) && source.Closed, "Start failure");
                source = new Source();
                recorder.Start("mic", "", path);
                source.Send(440, 1);
                recorder.Dispose();
                Check(!File.Exists(path) && source.Closed, "Shutdown");
                Console.WriteLine("Recorder tests passed");
            }
            finally
            {
                recorder.Dispose();
                File.Delete(path);
            }
        }
    }
}
#endif
