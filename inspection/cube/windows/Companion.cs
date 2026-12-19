using System;
using System.Diagnostics;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

// Tray companion for the CVAT Harness HUD.
//
// The desktop is the interaction surface, not the intelligence: it stores the
// connection settings, opens the active CVAT job, and shows the agent's state.
// Models, the agent loop and every CVAT write live on the server. The worker
// token is saved per user in the registry and is never displayed or logged.
//
// Compiled with the .NET Framework compiler, so it stays within C# 5.
internal static class Companion
{
    private const string KeyPath = @"Software\CVATHarness\Inspection";
    private const int HotkeyToggle = 1;
    private const int HotkeyTalk = 2;
    private const uint MOD_ALT = 0x1, MOD_CONTROL = 0x2, MOD_NOREPEAT = 0x4000;
    private const int WM_HOTKEY = 0x0312;

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint modifiers, uint vk);

    [DllImport("user32.dll")]
    private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

    [DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int vKey);

    private sealed class HotkeyWindow : NativeWindow, IDisposable
    {
        private readonly System.Windows.Forms.Timer _held = new System.Windows.Forms.Timer { Interval = 50 };
        private bool _talking;
        public event Action Toggle;
        public event Action TalkStart;
        public event Action TalkStop;

        public HotkeyWindow()
        {
            CreateHandle(new CreateParams());
            RegisterHotKey(Handle, HotkeyToggle, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, (uint)Keys.J);
            RegisterHotKey(Handle, HotkeyTalk, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, (uint)Keys.K);
            // WM_HOTKEY only arrives on keydown, so release is observed by polling.
            _held.Tick += (s, e) =>
            {
                if (_talking && (GetAsyncKeyState((int)Keys.K) & 0x8000) == 0)
                {
                    _talking = false;
                    _held.Stop();
                    if (TalkStop != null) TalkStop();
                }
            };
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == WM_HOTKEY)
            {
                int id = m.WParam.ToInt32();
                if (id == HotkeyToggle && Toggle != null) Toggle();
                if (id == HotkeyTalk && !_talking)
                {
                    _talking = true;
                    _held.Start();
                    if (TalkStart != null) TalkStart();
                }
            }
            base.WndProc(ref m);
        }

        public void Dispose()
        {
            _held.Dispose();
            UnregisterHotKey(Handle, HotkeyToggle);
            UnregisterHotKey(Handle, HotkeyTalk);
            DestroyHandle();
        }
    }

    private sealed class Settings
    {
        public string Server { get; set; }
        public string Token { get; set; }
    }

    [STAThread]
    private static void Main()
    {
        bool first;
        using (var instance = new Mutex(true, @"Local\CVATHarnessInspectionTray", out first))
        {
            if (!first) return;
            Application.EnableVisualStyles();
            using (var menu = new ContextMenuStrip())
            using (var icon = new NotifyIcon())
            using (var hotkeys = new HotkeyWindow())
            {
                var settings = LoadSettings();
                var server = new ToolStripMenuItem("Server: " + (settings.Server ?? "not configured"));
                server.Enabled = false;
                var status = new ToolStripMenuItem("Ready") { Enabled = false };
                menu.Items.Add(server);
                menu.Items.Add("Configure server and token…", null, (s, e) => ShowSettings());
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Open inspection job", null, (s, e) => OpenJob());
                menu.Items.Add("Show HUD in active CVAT tab", null, (s, e) => ShowHudHint());
                menu.Items.Add("Push to talk (Ctrl+Alt+K)");
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add(status);
                menu.Items.Add("Exit", null, (s, e) => Application.ExitThread());

                hotkeys.Toggle += ShowHudHint;
                hotkeys.TalkStart += () =>
                {
                    status.Text = "Listening…";
                    icon.Text = "CVAT Harness · listening";
                };
                hotkeys.TalkStop += () =>
                {
                    status.Text = "Ready";
                    icon.Text = "CVAT Harness inspection";
                };

                icon.Icon = SystemIcons.Application;
                icon.Text = "CVAT Harness inspection";
                icon.ContextMenuStrip = menu;
                icon.DoubleClick += (s, e) => OpenJob();
                icon.Visible = true;
                Application.Run();
                icon.Visible = false;
            }
        }
    }

    private static Settings LoadSettings()
    {
        using (var key = Registry.CurrentUser.OpenSubKey(KeyPath))
        {
            return new Settings
            {
                Server = key == null ? null : key.GetValue("Server") as string,
                Token = key == null ? null : key.GetValue("Token") as string,
            };
        }
    }

    private static void ShowSettings()
    {
        using (var form = new Form
        {
            Text = "CVAT Harness connection",
            Width = 420,
            Height = 170,
            FormBorderStyle = FormBorderStyle.FixedDialog,
            StartPosition = FormStartPosition.CenterScreen,
        })
        {
            var settings = LoadSettings();
            var server = new TextBox
            {
                Left = 12,
                Top = 24,
                Width = 380,
                Text = settings.Server ?? "http://127.0.0.1:8913",
            };
            var token = new TextBox { Left = 12, Top = 68, Width = 380, UseSystemPasswordChar = true };
            var save = new Button
            {
                Text = "Save",
                Left = 300,
                Top = 100,
                Width = 90,
                DialogResult = DialogResult.OK,
            };
            form.Controls.Add(new Label { Text = "Worker URL", Left = 12, Top = 8, Width = 200 });
            form.Controls.Add(server);
            form.Controls.Add(new Label { Text = "Worker token", Left = 12, Top = 52, Width = 200 });
            form.Controls.Add(token);
            form.Controls.Add(save);
            if (form.ShowDialog() != DialogResult.OK) return;
            Uri uri;
            if (!Uri.TryCreate(server.Text.Trim(), UriKind.Absolute, out uri) ||
                (uri.Host != "127.0.0.1" && uri.Host != "localhost"))
            {
                // On-prem servers arrive later over TLS; the worker is loopback today.
                MessageBox.Show("Enter a loopback worker URL such as http://127.0.0.1:8913",
                    "CVAT Harness connection");
                return;
            }
            using (var key = Registry.CurrentUser.CreateSubKey(KeyPath))
            {
                key.SetValue("Server", uri.GetLeftPart(UriPartial.Authority));
                if (token.Text.Length >= 32) key.SetValue("Token", token.Text);
            }
        }
    }

    private static void OpenJob()
    {
        var settings = LoadSettings();
        if (settings.Server == null)
        {
            ShowSettings();
            return;
        }
        string job = ReadActiveJob();
        if (job == null)
        {
            MessageBox.Show("Open a CVAT task/job first, then choose “Open inspection job”.",
                "CVAT Harness");
            return;
        }
        Process.Start(new ProcessStartInfo(JobUrl(job)) { UseShellExecute = true });
    }

    // The HUD reads task and job ids from the page URL: /tasks/<task>/jobs/<job>.
    private static string JobUrl(string job)
    {
        string[] parts = job.Split('/');
        if (parts.Length != 2) throw new ArgumentException("ActiveJob must be task/job");
        return "https://app.cvat.ai/tasks/" + parts[0] + "/jobs/" + parts[1];
    }

    private static string ReadActiveJob()
    {
        using (var key = Registry.CurrentUser.OpenSubKey(KeyPath))
        {
            // Written by the HUD when it binds a job; the desktop never sees CVAT credentials.
            return key == null ? null : key.GetValue("ActiveJob") as string;
        }
    }

    private static void ShowHudHint()
    {
        MessageBox.Show(
            "Focus your open CVAT job in the managed browser profile, then press Ctrl+Alt+J " +
            "or click the CVAT Harness toolbar icon to open the HUD in that tab.",
            "Show CVAT Harness HUD");
    }
}