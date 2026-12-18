using System;
using System.Diagnostics;
using System.Drawing;
using System.Threading;
using System.Windows.Forms;

internal static class Companion
{
    private const string Job = "https://app.cvat.ai/tasks/2845121/jobs/4840523";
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
            {
                menu.Items.Add("Open inspection job", null, (s, e) => OpenJob());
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

    private static void OpenJob()
    {
        try { Process.Start(new ProcessStartInfo(Job) { UseShellExecute = true }); }
        catch (System.ComponentModel.Win32Exception ex)
        { MessageBox.Show(ex.Message, "Could not open CVAT"); }
    }
}
