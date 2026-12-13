using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("Cadence")]
[assembly: AssemblyDescription("Local music transcription and sheet music")]
[assembly: AssemblyProduct("Cadence")]
[assembly: AssemblyVersion("0.2.1.0")]
[assembly: AssemblyFileVersion("0.2.1.0")]

namespace Cadence
{
    internal sealed class Studio : Form
    {
        static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
        static readonly string Profile = Path.Combine(Environment.GetFolderPath(
            Environment.SpecialFolder.LocalApplicationData), "CadenceStudio", "WebView");
        readonly string session = Path.Combine(Path.GetTempPath(), "Cadence-" + Guid.NewGuid().ToString("N"));
        readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 65536 };
        readonly WebView2 browser = new WebView2 { Dock = DockStyle.Fill, Visible = false };
        readonly Label splash = new Label {
            Text = "Cadence\n\nOpening your music studio…", Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleCenter, ForeColor = Color.FromArgb(180, 239, 211),
            Font = new Font("Segoe UI", 17, FontStyle.Regular)
        };
        readonly HttpClient local = new HttpClient(new HttpClientHandler {
            UseProxy = false, AllowAutoRedirect = false, UseCookies = false
        }) { Timeout = TimeSpan.FromMinutes(6) };
        readonly Recorder recorder;
        readonly StringBuilder diagnostics = new StringBuilder();
        Process engine;
        string address;
        bool closing, loaded, exporting, dirty, active, fatal;

        [STAThread] static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            try { Application.Run(new Studio()); }
            catch (Exception error) { MessageBox.Show(error.Message, "Cadence", MessageBoxButtons.OK, MessageBoxIcon.Error); }
        }

        Studio()
        {
            Text = "Cadence";
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            BackColor = Color.FromArgb(19, 46, 48);
            StartPosition = FormStartPosition.CenterScreen;
            var area = Screen.PrimaryScreen.WorkingArea;
            ClientSize = new Size(Math.Min(1280, area.Width - 40), Math.Min(850, area.Height - 75));
            MinimumSize = new Size(Math.Min(870, area.Width), Math.Min(600, area.Height));
            AutoScaleMode = AutoScaleMode.Dpi;
            AutoScaleDimensions = new SizeF(96F,96F);
            Controls.Add(splash);
            Controls.Add(browser);
            recorder = new Recorder(Emit);
            Shown += Boot;
        }

        async Task<string> Launch()
        {
            Directory.CreateDirectory(session);
            var settings = new ProcessStartInfo {
                FileName = Path.Combine(Root, "runtime", "python.exe"),
                WorkingDirectory = Path.Combine(Root, "engine"),
                Arguments = "-E -s -B -X utf8 -u server.py --session \"" + session + "\" --watch-stdin",
                UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true,
                RedirectStandardError = true, StandardErrorEncoding = Encoding.UTF8
            };
            engine = new Process { StartInfo = settings, EnableRaisingEvents = true };
            engine.ErrorDataReceived += (s, e) => {
                if (e.Data == null) return;
                lock (diagnostics) {
                    diagnostics.AppendLine(e.Data);
                    if (diagnostics.Length > 2048) diagnostics.Remove(0, diagnostics.Length - 2048);
                }
            };
            engine.Exited += (s, e) => OnUI(() => {
                if (loaded) Fail("The local engine stopped. Reopen Cadence to start a new session.");
            });
            engine.Start();
            engine.BeginErrorReadLine();
            var firstLine = engine.StandardOutput.ReadLineAsync();
            if (await Task.WhenAny(firstLine, Task.Delay(60000)) != firstLine)
                throw new TimeoutException("The local engine took too long to start.");
            var url = await firstLine;
            if (url == null || !Regex.IsMatch(url, @"\Ahttp://127\.0\.0\.1:\d{1,5}/[a-zA-Z0-9_-]{24,64}/\z"))
                throw new InvalidDataException("Could not start the music engine. Check that the complete app was installed.");
            _ = engine.StandardOutput.ReadToEndAsync();
            return url;
        }

        async void Boot(object sender, EventArgs args)
        {
            try
            {
                address = await Launch();
                if (closing) return;
                var env = await CoreWebView2Environment.CreateAsync(null, Profile);
                if (closing) return;
                await browser.EnsureCoreWebView2Async(env);
                if (closing) return;
                var view = browser.CoreWebView2;
                view.Settings.AreHostObjectsAllowed = false;
                view.Settings.AreBrowserAcceleratorKeysEnabled = false;
                view.Settings.AreDefaultContextMenusEnabled = false;
                view.Settings.AreDevToolsEnabled = false;
                view.Settings.IsStatusBarEnabled = false;
                view.Settings.IsZoomControlEnabled = false;
                view.Settings.IsWebMessageEnabled = true;
                view.NewWindowRequested += (s, e) => e.Handled = true;
                view.PermissionRequested += (s, e) => e.State = CoreWebView2PermissionState.Deny;
                view.NavigationStarting += (s, e) => { if (e.Uri != address || loaded) e.Cancel = true; };
                view.NavigationCompleted += (s, e) => {
                    if (closing || loaded) return;
                    if (!e.IsSuccess || view.Source != address) {
                        Fail("Cadence could not display the score. " + e.WebErrorStatus);
                        return;
                    }
                    loaded = true;
                    splash.Visible = false;
                    browser.Visible = true;
                    browser.Focus();
                };
                view.ProcessFailed += (s, e) => {
                    if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                        e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                        Fail("The display stopped unexpectedly. Reopen Cadence to continue.");
                };
                view.WebMessageReceived += (s,e) => {
                    if (closing || e.Source != address || view.Source != address) return;
                    string message = e.WebMessageAsJson;
                    // Defer modal file and print dialogs until outside the WebView event.
                    OnUI(() => Receive(message));
                };
                view.Navigate(address);
            }
            catch (WebView2RuntimeNotFoundException)
            {
                if (closing) return;
                if (MessageBox.Show(this, "The Microsoft Edge WebView2 Runtime is missing. Open Microsoft’s download page? Install the Evergreen Runtime, then reopen Cadence.",
                    "Cadence", MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
                    Process.Start(new ProcessStartInfo("https://developer.microsoft.com/microsoft-edge/webview2/") { UseShellExecute = true });
                Close();
            }
            catch (Exception ex) { Fail(ex.Message); }
        }

        void OnUI(Action action)
        {
            if (closing || IsDisposed || !IsHandleCreated) return;
            try { BeginInvoke(new Action(() => { if (!closing && !IsDisposed) action(); })); }
            catch (InvalidOperationException) { }
        }
        void Emit(object payload)
        {
            OnUI(() => {
                if (browser.CoreWebView2?.Source == address)
                    browser.CoreWebView2.PostWebMessageAsJson(json.Serialize(payload));
            });
        }

        async void Receive(string message)
        {
            try
            {
                var values = json.Deserialize<Dictionary<string,object>>(message);
                string Get(string key) => values.TryGetValue(key,out var value) ? value as string ?? "" : "";
                switch (Get("action"))
                {
                    case "devices":
                        var source = Get("source");
                        Emit(new {type="devices", source, devices=recorder.Devices(source)});
                        break;
                    case "record":
                        recorder.Start(Get("source"), Get("deviceId"), Path.Combine(session, "capture.wav"));
                        break;
                    case "stop": recorder.Stop(false); break;
                    case "discard": recorder.Stop(true); break;
                    case "print": browser.CoreWebView2.ShowPrintUI(CoreWebView2PrintDialogKind.Browser); break;
                    case "save": await Save(Get("path"), Get("filename")); break;
                    case "state":
                        dirty = values.TryGetValue("dirty",out var d) && d is true;
                        active = values.TryGetValue("active",out var a) && a is true;
                        Text = (dirty ? "* " : "") + Get("title").Replace("\n"," ").Replace("\r"," ") + "  |  Cadence";
                        break;
                }
            }
            catch (Exception ex) { Emit(new { type="error", message=ex.Message }); }
        }

        static readonly Dictionary<string,string> Formats = new Dictionary<string,string> {
            ["pdf"]="PDF score", ["musicxml"]="MusicXML score", ["mid"]="MIDI notes",
            ["wav"]="Wave audio", ["cadence"]="Cadence project"
        };
        async Task Save(string path, string name)
        {
            if (exporting) throw new InvalidOperationException("Finish the current export first.");
            if (!Regex.IsMatch(path, @"\Aexport/((all|drums|bass|piano|guitar|vocals|other)\.(pdf|mid|musicxml|wav)|all\.cadence)\z"))
                throw new InvalidDataException("Unsupported export.");
            var ext = path.Substring(path.LastIndexOf('.')+1);
            var invalid = Path.GetInvalidFileNameChars();
            var safeName = new string(name.Select(c => invalid.Contains(c) ? '_' : c).ToArray()).Trim(' ','.');
            if (Regex.IsMatch(safeName, @"^(con|prn|aux|nul|com\d|lpt\d)\.",RegexOptions.IgnoreCase)) safeName="_"+safeName;
            using var picker = new SaveFileDialog {
                FileName = safeName, DefaultExt = ext, AddExtension = true, OverwritePrompt = true,
                Filter = Formats[ext] + " (*." + ext + ")|*." + ext, Title = "Save " + Formats[ext]
            };
            exporting = true;
            string temp = null;
            try
            {
                if (picker.ShowDialog(this) != DialogResult.OK) { Emit(new { type="done", saved=false }); return; }
                var target = picker.FileName;
                if (!String.Equals(Path.GetExtension(target), "."+ext, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Please keep the ."+ext+" filename extension.");
                temp = Path.Combine(Path.GetDirectoryName(target), ".cadence-" + Guid.NewGuid().ToString("N") + ".tmp");
                using (var response = await local.GetAsync(address + path, HttpCompletionOption.ResponseHeadersRead))
                {
                    response.EnsureSuccessStatusCode();
                    using var destination = new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None,131072,true);
                    await response.Content.CopyToAsync(destination);
                    if (destination.Length == 0 || destination.Length != response.Content.Headers.ContentLength)
                        throw new IOException("Incomplete export. Check free disk space.");
                }
                if (File.Exists(target)) File.Replace(temp,target,null);
                else File.Move(temp,target);
                Emit(new { type="done", saved=true, project=ext=="cadence" });
            }
            finally
            {
                exporting=false;
                if (temp != null && File.Exists(temp)) try { File.Delete(temp); } catch (IOException) { }
            }
        }
        void Fail(string message)
        {
            if (closing || fatal) return;
            fatal=true;
            lock (diagnostics) { if (diagnostics.Length>0) message+="\n\n"+diagnostics.ToString(); }
            MessageBox.Show(this,message,"Cadence",MessageBoxButtons.OK,MessageBoxIcon.Error);
            Close();
        }
        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (!fatal && e.CloseReason == CloseReason.UserClosing)
            {
                if (exporting) { e.Cancel=true; return; }
                if ((dirty||active) && MessageBox.Show(this,
                    active ? "Stop the current task and close Cadence? Unsaved work will be lost." :
                             "Close without saving your project? Cancel to return and use Save project.",
                    "Cadence",MessageBoxButtons.OKCancel,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)
                    != DialogResult.OK) { e.Cancel=true; return; }
            }
            closing=true;
            recorder.Dispose();
            browser.Dispose();
            local.Dispose();
            try
            {
                if (engine != null && !engine.HasExited)
                {
                    engine.StandardInput.Close();
                    if (!engine.WaitForExit(2500)) { engine.Kill(); engine.WaitForExit(1000); }
                }
            }
            catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { }
            engine?.Dispose();
            try { if (Directory.Exists(session)) Directory.Delete(session,true); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            base.OnFormClosing(e);
        }
    }
}
