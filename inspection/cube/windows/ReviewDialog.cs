// Native, offline review surface. Input and output use private parent-process pipes.
using System;
using System.Drawing;
using System.Globalization;
using System.Linq;
using System.Speech.Recognition;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class ReviewDialog
{
    public sealed class Request
    {
        public string digest { get; set; }
        public string challenge { get; set; }
        public string details { get; set; }
        public double expires { get; set; }
    }

    public static int Run()
    {
        var json = new JavaScriptSerializer { MaxJsonLength = 2097152 };
        var request = json.Deserialize<Request>(Console.In.ReadToEnd());
        if (request == null || request.challenge == null || request.challenge.Length != 6 ||
            !request.challenge.All(c => c >= '0' && c <= '9') || String.IsNullOrEmpty(request.details))
            return 2;
        var epoch = new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc);
        var expiry = epoch.AddSeconds(request.expires);
        if (DateTime.UtcNow >= expiry) return 2;
        string transcript = null;
        using (var dialog = new Form { Text = "CVAT Harness · review annotation batch", Width = 650, Height = 510,
            StartPosition = FormStartPosition.CenterScreen })
        using (var deadline = new Timer { Interval = 250 })
        using (var engine = new SpeechRecognitionEngine(new CultureInfo("en-US")))
        {
            var digits = new[] { "zero","one","two","three","four","five","six","seven","eight","nine" };
            var grammar = new GrammarBuilder { Culture = engine.RecognizerInfo.Culture };
            grammar.Append("confirm");
            grammar.Append(new GrammarBuilder(new Choices(digits)), 6, 6);
            engine.LoadGrammar(new Grammar(grammar));
            var details = new TextBox { Dock = DockStyle.Fill, Multiline = true, ReadOnly = true,
                ScrollBars = ScrollBars.Vertical, Text = request.details.Replace("\n", Environment.NewLine) };
            var buttons = new FlowLayoutPanel { Dock = DockStyle.Bottom, AutoSize = true };
            var listen = new Button { Text = "Speak challenge", AutoSize = true };
            var confirm = new Button { Text = "Confirm reviewed batch", AutoSize = true, Enabled = false };
            var cancel = new Button { Text = "Cancel", AutoSize = true, DialogResult = DialogResult.Cancel };
            var status = new Label { Text = "Say confirm, then each digit: " + String.Join(" ", request.challenge.ToCharArray()),
                Dock = DockStyle.Bottom, Height = 35 };
            buttons.Controls.AddRange(new Control[] { listen, confirm, cancel });
            dialog.Controls.AddRange(new Control[] { details, status, buttons });
            dialog.CancelButton = cancel;
            engine.RecognizeCompleted += (s,e) => {
                if (dialog.IsDisposed || !dialog.IsHandleCreated) return;
                dialog.BeginInvoke((Action)(() => {
                    if (dialog.IsDisposed || DateTime.UtcNow >= expiry) return;
                    listen.Enabled = true;
                    if (e.Cancelled || e.Error != null || e.Result == null || e.Result.Confidence < 0.85f)
                    { status.Text = "Speech unclear. Speak the challenge again: " + request.challenge; return; }
                    var words = e.Result.Words.Select(w => w.Text.ToLowerInvariant()).ToArray();
                    if (words.Length == 7 && words[0] == "confirm" &&
                        String.Concat(words.Skip(1).Select(w => Array.IndexOf(digits,w).ToString(CultureInfo.InvariantCulture))) == request.challenge)
                    {
                        transcript = "confirm " + request.challenge;
                        confirm.Enabled = true; listen.Enabled = false;
                        status.Text = "Voice matched. Review the batch and select Confirm.";
                    }
                    else status.Text = "Challenge mismatch. Try again: " + request.challenge;
                }));
            };
            listen.Click += (s,e) => {
                listen.Enabled = false;
                try { engine.SetInputToDefaultAudioDevice(); engine.RecognizeAsync(RecognizeMode.Single); }
                catch (InvalidOperationException) { dialog.Close(); }
            };
            confirm.Click += (s,e) => {
                if (transcript != null && DateTime.UtcNow < expiry) dialog.DialogResult = DialogResult.OK;
            };
            deadline.Tick += (s,e) => { if (DateTime.UtcNow >= expiry) dialog.Close(); };
            SessionSwitchEventHandler sessionChanged = (s,e) => {
                if (dialog.IsHandleCreated && !dialog.IsDisposed)
                    dialog.BeginInvoke((Action)(() => dialog.Close()));
            };
            SystemEvents.SessionSwitch += sessionChanged;
            try {
                deadline.Start();
                if (dialog.ShowDialog() != DialogResult.OK || DateTime.UtcNow >= expiry) return 1;
                Console.Out.Write(json.Serialize(new { digest = request.digest, transcript = transcript }));
                return 0;
            } finally { SystemEvents.SessionSwitch -= sessionChanged; }
        }
    }
}
