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
// Models and the agent loop live on the server. The tray stores no worker
// token; the read-only HUD accepts a transient session token.
//
// Compiled with the .NET Framework compiler, so it stays within C# 5.
internal static class Companion
{
    private const string KeyPath = @"Software\CVATHarness\Inspection";
    private sealed class Settings
    {
        public string Server { get; set; }
    }

    [STAThread]
    private static void Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--review")
        {
            try { Environment.ExitCode = ReviewDialog.Run(); }
            catch (Exception) { Environment.ExitCode = 2; }
            return;
        }
        bool first;
        using (var instance = new Mutex(true, @"Local\CVATHarnessInspectionTray", out first))
        {
            if (!first) return;
            using (var key = Registry.CurrentUser.OpenSubKey(KeyPath, true))
            {
                if (key != null) key.DeleteValue("Token", false);
            }
            Application.EnableVisualStyles();
            using (var menu = new ContextMenuStrip())
            using (var icon = new NotifyIcon())
            {
                var settings = LoadSettings();
                var server = new ToolStripMenuItem("Server: " + (settings.Server ?? "not configured"));
                server.Enabled = false;
                var status = new ToolStripMenuItem("Ready") { Enabled = false };
                menu.Items.Add(server);
                menu.Items.Add("Configure server…", null, (s, e) => ShowSettings());
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add("Open inspection job", null, (s, e) => OpenJob());
                menu.Items.Add("Show HUD in active CVAT tab", null, (s, e) => ShowHudHint());
                menu.Items.Add("Push to talk in the open job HUD (Ctrl+Alt+K)").Enabled = false;
                menu.Items.Add(new ToolStripSeparator());
                menu.Items.Add(status);
                menu.Items.Add("Exit", null, (s, e) => Application.ExitThread());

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
            var save = new Button
            {
                Text = "Save",
                Left = 300,
                Top = 54,
                Width = 90,
                DialogResult = DialogResult.OK,
            };
            form.Controls.Add(new Label { Text = "Worker URL", Left = 12, Top = 8, Width = 200 });
            form.Controls.Add(server);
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
                key.DeleteValue("Token", false);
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
        int taskId, jobId;
        if (parts.Length != 2 || !Int32.TryParse(parts[0], out taskId) || !Int32.TryParse(parts[1], out jobId) || taskId <= 0 || jobId <= 0)
            throw new ArgumentException("ActiveJob must be positive task/job IDs");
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