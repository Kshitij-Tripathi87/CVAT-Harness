using System;
using System.Drawing;
using System.Threading;
using System.Windows.Forms;

internal static class Companion
{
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
                menu.Items.Add("Use the current CVAT job…", null, (s, e) => ShowLaunchInstructions());
                menu.Items.Add("Exit", null, (s, e) => Application.ExitThread());
                icon.Icon = SystemIcons.Application;
                icon.Text = "CVAT Harness inspection";
                icon.ContextMenuStrip = menu;
                icon.DoubleClick += (s, e) => ShowLaunchInstructions();
                icon.Visible = true;
                Application.Run();
                icon.Visible = false;
            }
        }
    }

    private static void ShowLaunchInstructions()
    {
        MessageBox.Show("Focus your open CVAT job in the managed Chrome profile. Click the CVAT Harness toolbar icon to open the HUD in that tab. Your administrator must enroll the extension first.", "Launch CVAT Harness");
    }
}
