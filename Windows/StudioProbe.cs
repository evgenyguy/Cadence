// Test-only harness. Load the installed WinForms app in a fresh process without a debugging port.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class StudioProbe
{
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string Audio = Path.Combine(Root, "engine", "sample", "all.wav");
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static CoreWebView2 web;
    static string session;

    public sealed class State
    {
        public string title { get; set; }
        public string stage { get; set; }
        public string revision { get; set; }
        public bool error { get; set; }
        public bool demo { get; set; }
        public bool page { get; set; }
        public int progress { get; set; }
        public int bass { get; set; }
        public int drums { get; set; }
    }

    static async Task<State> Read()
    {
        string result = await web.ExecuteScriptAsync(@"(() => {
            const get = id => document.getElementById(id)
            const text = id => get(id)?.textContent || ''
            const count = id => Number(document.querySelector('[data-part='+id+'] .count')?.textContent || 0)
            const sheet = document.querySelector('#paper img.page')
            const open = get('modal').open
            return {
                title:text('title'), demo:!get('badge').hidden,
                error:open && Boolean(text('why')), stage:open ? text('stage') : '',
                progress:open ? parseInt(text('pct')) || 0 : 0,
                page:Boolean(sheet?.complete && sheet.naturalWidth > 0),
                revision:sheet && new URL(sheet.src).searchParams.get('v'),
                bass:count('bass'), drums:count('drums')
            }
        })()");
        var s = Json.Deserialize<State>(result);
        if (s == null || s.error) throw new Exception("Score viewer reported an error");
        return s;
    }

    static async Task<string> Demo()
    {
        for (int i = 0; i < 150; ++i)
        {
            State s = await Read();
            if (s.demo && s.page && s.title == "Harbor Lights") return s.revision;
            await Task.Delay(200);
        }
        throw new Exception("Demo never rendered");
    }

    static async Task WaitForScore(string title, string previous)
    {
        var watch = Stopwatch.StartNew();
        int highest = 0;
        string stage = "";
        while (watch.Elapsed.TotalSeconds < 300)
        {
            State s = await Read();
            highest = Math.Max(s.progress, highest);
            if (!String.IsNullOrEmpty(s.stage) && stage != s.stage)
            {
                stage = s.stage;
                Console.WriteLine("{0} +{1:F1}s {2}% {3}", title, watch.Elapsed.TotalSeconds, s.progress, stage);
            }
            if (s.title == title && !s.demo && s.page && s.revision != previous)
            {
                if (highest < 1 || s.bass < 1 || s.drums < 1)
                    throw new Exception("Missing visible progress, bass notes or percussion");
                Console.WriteLine("{0} +{1:F1}s success, bass {2} and drums {3}", title, watch.Elapsed.TotalSeconds, s.bass, s.drums);
                await web.ExecuteScriptAsync("document.getElementById('demo').click(),document.getElementById('replace')?.click()");
                return;
            }
            if (highest == 0 && watch.Elapsed.TotalSeconds > 90) break;
            await Task.Delay(200);
        }
        throw new Exception(title + " stalled at " + highest + "% " + stage);
    }

    static async Task Record(string source, int channels)
    {
        string previous = await Demo();
        string target = Path.Combine(session, "capture.wav");
        string ffmpeg = Directory.GetFiles(Path.Combine(Root, "runtime", "Lib", "site-packages",
            "imageio_ffmpeg", "binaries"), "ffmpeg*.exe").Single();
        var cmd = new ProcessStartInfo(ffmpeg, String.Format(
            "-nostdin -n -loglevel quiet -i \"{0}\" -ar 48000 -ac {1} -c:a pcm_s16le \"{2}\"",
            Audio, channels, target)) { UseShellExecute = false, CreateNoWindow = true };
        using (var proc = Process.Start(cmd))
        {
            if (!proc.WaitForExit(20000) || proc.ExitCode != 0) throw new Exception("Test recording conversion failed");
        }
        await web.ExecuteScriptAsync("captureName=" + Json.Serialize(source));
        web.PostWebMessageAsJson("{\"type\":\"recorded\"}");
        await WaitForScore(source + " recording", previous);
        if (File.Exists(target)) throw new Exception("The engine did not consume the simulated recording");
    }

    static async Task Import()
    {
        string previous = await Demo();
        string doc = await web.CallDevToolsProtocolMethodAsync("DOM.getDocument", "{\"depth\":0}");
        dynamic root = Json.Deserialize<dynamic>(doc);
        var query = Json.Serialize(new { nodeId = root["root"]["nodeId"], selector = "#file" });
        string element = await web.CallDevToolsProtocolMethodAsync("DOM.querySelector", query);
        dynamic input = Json.Deserialize<dynamic>(element);
        var files = Json.Serialize(new { nodeId = input["nodeId"], files = new[] { Audio } });
        await web.CallDevToolsProtocolMethodAsync("DOM.setFileInputFiles", files);
        await WaitForScore("all", previous);
    }

    [STAThread]
    static int Main()
    {
        if (Environment.GetEnvironmentVariable("GITHUB_ACTIONS") != "true") return 2;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        var assembly = Assembly.LoadFrom(Path.Combine(Root, "Cadence.exe"));
        var studio = assembly.GetType("Cadence.Studio", true);
        using (var form = (Form)Activator.CreateInstance(studio, true))
        {
            session = (string)studio.GetField("session", BindingFlags.Instance | BindingFlags.NonPublic).GetValue(form);
            var browser = form.Controls.OfType<WebView2>().Single();
            bool complete = false;
            form.Shown += async (sender, args) =>
            {
                try
                {
                    for (int i = 0; i < 400 && !form.Text.Contains("Harbor Lights"); ++i)
                        await Task.Delay(250);
                    if (!form.Text.Contains("Harbor Lights")) throw new Exception("The test form did not load");
                    web = browser.CoreWebView2;
                    await Record("Microphone", 1);
                    await Record("System audio", 2);
                    await Import();
                    await Demo();
                    complete = true;
                    form.Close();
                }
                catch (Exception ex)
                {
                    Console.Error.WriteLine("Desktop test failed. " + ex.GetType().Name + " " + ex.Message);
                    Environment.Exit(1);
                }
            };
            Application.Run(form);
            Console.WriteLine("Windows form closed. Completed all three inputs: " + complete);
            return complete ? 0 : 1;
        }
    }
}
